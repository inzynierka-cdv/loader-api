"""Measurements for the thesis: what each loading and reading choice costs on this database.

Every experiment runs inside one transaction that is rolled back, so the database is left as it was.
Run it in the container, on an otherwise idle database:

    docker compose exec loader python -m scripts.benchmark --rows 10000

The output is a Markdown table that goes into the README together with the date and the machine.
"""

import argparse
import json
import statistics
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import Connection, text

from app.core.parsers import parse_records
from app.core.processing import build_table
from app.core.registry import CONTRACTS
from app.db.session import engine

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


def timed(function: Callable[[], object]) -> float:
    started = time.perf_counter()
    function()
    return time.perf_counter() - started


def median_ms(function: Callable[[], object], repeat: int = 15) -> float:
    return statistics.median(timed(function) for _ in range(repeat)) * 1000


def sedia_records(count: int) -> list[dict]:
    source = parse_records(CONTRACTS["sedia"], (FIXTURES / "sedia_search.json").read_bytes())
    return [source[i % len(source)] for i in range(count)]


def new_file(conn: Connection) -> int:
    return conn.execute(
        text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('bench', 'b', :p, '1') RETURNING id"),
        {"p": str(uuid.uuid4())},
    ).scalar_one()


def raw_inserts(conn: Connection, rows: int) -> list[tuple[str, float]]:
    """Per-row INSERT, executemany and COPY into the same kind of table (a jsonb payload per row)."""
    from app.core.db_load import load_raw

    records = sedia_records(rows)
    file_id = new_file(conn)
    results = []

    def per_row() -> None:
        for number, record in enumerate(records, start=1):
            conn.execute(
                text("INSERT INTO raw.sedia_topic (_file_id, _row_num, payload) VALUES (:f, :n, CAST(:p AS jsonb))"),
                {"f": file_id, "n": number, "p": json.dumps(record)},
            )

    def many() -> None:
        conn.execute(
            text("INSERT INTO raw.sedia_topic (_file_id, _row_num, payload) VALUES (:f, :n, CAST(:p AS jsonb))"),
            [{"f": file_id, "n": n, "p": json.dumps(r)} for n, r in enumerate(records, start=1)],
        )

    for label, function in (("INSERT per row", per_row), ("executemany", many), ("COPY", lambda: load_raw(conn, "raw.sedia_topic", file_id, records))):
        conn.exec_driver_sql("SAVEPOINT bench")
        results.append((label, timed(function) * 1000))
        conn.exec_driver_sql("ROLLBACK TO SAVEPOINT bench")
    return results


def synthetic_offers(rows: int, file_id: int) -> list[dict]:
    contract = CONTRACTS["sedia"]
    records = parse_records(contract, (FIXTURES / "sedia_search.json").read_bytes())
    meta = {"run_id": "bench", "landed_at": "2026-11-22T12:00:00+00:00", "source_url": "https://example.test/b"}
    template = build_table(contract.core[0], {"file": meta, "records": records}, file_id).rows
    return [
        {**template[i % len(template)], "numer_naboru": f"bench:{i}", "identyfikator": f"bench-{i}", "_file_id": file_id}
        for i in range(rows)
    ]


def core_upserts(conn: Connection, rows: int) -> list[tuple[str, float]]:
    """The same upsert as one statement per row, as one executemany, and set-based from a COPY into a staging table."""
    from app.core.load_modes import apply_load_mode

    spec = CONTRACTS["sedia"].core[0]
    file_id = new_file(conn)
    data = synthetic_offers(rows, file_id)
    columns = list(data[0])
    results = []

    def stage_and_merge() -> None:
        conn.exec_driver_sql(f"CREATE TEMP TABLE stage (LIKE {spec.table} INCLUDING DEFAULTS) ON COMMIT DROP")
        cursor = conn.connection.cursor()
        with cursor.copy(f"COPY stage ({', '.join(columns)}) FROM STDIN") as copy:
            for row in data:
                copy.write_row([None if row[c] is None else (json.dumps(row[c]) if isinstance(row[c], list) else row[c]) for c in columns])
        cursor.close()
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns if c not in spec.key)
        conn.exec_driver_sql(
            f"INSERT INTO {spec.table} ({', '.join(columns)}) SELECT {', '.join(columns)} FROM stage "
            f"ON CONFLICT ({', '.join(spec.key)}) DO UPDATE SET {updates}"
        )
        conn.exec_driver_sql("DROP TABLE stage")

    variants = (
        ("upsert, one statement per row", lambda: [apply_load_mode(conn, spec, [row]) for row in data]),
        ("upsert, executemany (used)", lambda: apply_load_mode(conn, spec, data)),
        ("COPY to staging + INSERT SELECT", stage_and_merge),
    )
    for label, function in variants:
        for phase in ("new rows", "existing rows"):
            conn.exec_driver_sql("SAVEPOINT bench")
            if phase == "existing rows":
                apply_load_mode(conn, spec, data)
            results.append((f"{label} / {phase}", timed(function) * 1000))
            conn.exec_driver_sql("ROLLBACK TO SAVEPOINT bench")
    return results


def mart_reads(conn: Connection, rows: int) -> list[tuple[str, float]]:
    """Reading the offers mart: its defining query, the materialized view, and the view without its index."""
    file_id = new_file(conn)
    conn.execute(
        text(
            "INSERT INTO core.nabor (numer_naboru, zrodlo, url, tytul, nabor_od, nabor_do, url_kanoniczny, "
            "ostatni_run_id, ostatnio_widziany, _file_id, _row_hash, dla_sme) "
            "SELECT 'bench:' || g, (ARRAY['xlsx','feng','govpl','sedia','portal'])[1 + g % 5], 'https://example.test/x', "
            "'Nabór ' || g, now() + (g % 400 - 200) * interval '1 day', now() + (g % 400 - 150) * interval '1 day', "
            "CASE WHEN g % 4 = 0 THEN 'https://example.test/' || (g / 2) END, 'bench', now(), :f, 'h', g % 3 = 0 "
            "FROM generate_series(1, :n) g"
        ),
        {"f": file_id, "n": rows},
    )
    definition = conn.execute(text("SELECT pg_get_viewdef('marts.mart_offers'::regclass)")).scalar_one().rstrip(";")
    filter_sql = "status = 'otwarty' AND nabor_do < now() + interval '30 days' ORDER BY nabor_do LIMIT 50"
    results = [("Refresh the materialized view", timed(lambda: conn.exec_driver_sql("REFRESH MATERIALIZED VIEW marts.mart_offers")) * 1000)]
    results.append(
        ("Query on the defining SELECT", median_ms(lambda: conn.exec_driver_sql(f"SELECT * FROM ({definition}) m WHERE {filter_sql}").all(), 5))
    )
    results.append(
        ("Query on the materialized view", median_ms(lambda: conn.exec_driver_sql(f"SELECT * FROM marts.mart_offers WHERE {filter_sql}").all()))
    )
    conn.exec_driver_sql("DROP INDEX marts.mart_offers_status_nabor_do_idx")
    results.append(
        ("Same query without the (status, nabor_do) index", median_ms(lambda: conn.exec_driver_sql(f"SELECT * FROM marts.mart_offers WHERE {filter_sql}").all()))
    )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rows", type=int, default=10000)
    args = parser.parse_args()

    sections = (
        ("Writing raw records", raw_inserts),
        ("Merging into core.nabor", core_upserts),
        ("Reading the offers mart", mart_reads),
    )
    print(f"| Step ({args.rows} rows) | Time [ms] |\n|---|---:|")
    for title, experiment in sections:
        with engine.connect() as conn:
            transaction = conn.begin()
            try:
                for label, milliseconds in experiment(conn, args.rows):
                    print(f"| {title}: {label} | {milliseconds:,.1f} |")
            finally:
                transaction.rollback()


if __name__ == "__main__":
    main()
