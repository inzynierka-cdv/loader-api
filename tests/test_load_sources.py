import json

import pytest
from conftest import fixture_bytes
from sqlalchemy import Connection, text

from app.core.contracts import Contract, ParserSpec
from app.core.processing import RejectedFile
from app.core.registry import CONTRACTS

# source, fixture, records in the file, core table, rows expected in core, rejected rows
CASES = [
    ("sedia", "sedia_search.json", 12, "core.nabor", 11, 0),
    ("bzp", "bzp_notices.json", 6, "core.przetarg", 6, 0),
    ("ted", "ted_notices.json", 12, "core.przetarg", 12, 0),
    ("xlsx", "xlsx_krajowe.xlsx", 71, "core.nabor", 52, 0),
    ("xlsx", "xlsx_regionalne.xlsx", 135, "core.nabor", 124, 5),
    ("feng", "feng_harmonogram.xlsx", 26, "core.nabor", 26, 0),
    ("feng", "feng_paih.xlsx", 13, "core.nabor", 12, 0),
    ("portal", "portal_calls.html", 10, "core.nabor", 10, 0),
    ("govpl", "govpl_nfosigw.html", 38, "core.nabor", 38, 0),
    ("govpl", "govpl_mrirw.html", 24, "core.nabor", 24, 0),
]


def scalar(conn: Connection, sql: str, **params) -> object:
    return conn.execute(text(sql), params).scalar_one()


def core_count(conn: Connection, table: str, file_id: int) -> int:
    return scalar(conn, f"SELECT count(*) FROM {table} WHERE _file_id = :id", id=file_id)


@pytest.mark.parametrize(("source", "fixture", "records", "table", "rows", "rejected"), CASES)
def test_file_lands_in_raw_and_core(conn, land, source, fixture, records, table, rows, rejected) -> None:
    contract = CONTRACTS[source]
    file_id = land(contract, fixture)

    assert scalar(conn, f"SELECT count(*) FROM {contract.raw_table} WHERE _file_id = :id", id=file_id) == records
    assert core_count(conn, table, file_id) == rows
    assert scalar(conn, "SELECT count(*) FROM ops.rejected_rows WHERE file_id = :id", id=file_id) == rejected

    file = conn.execute(
        text(
            "SELECT status, rows_parsed, rows_rejected, contract_sha256, merged_at FROM ops.files WHERE id = :id"
        ),
        {"id": file_id},
    ).one()
    assert file.status == "CORE_MERGED"
    assert (file.rows_parsed, file.rows_rejected) == (records, rejected)
    assert file.contract_sha256 == contract.sha256
    assert file.merged_at is not None


def test_raw_keeps_the_record_as_it_was_parsed(conn: Connection, land) -> None:
    file_id = land(CONTRACTS["sedia"], "sedia_search.json")
    stored = scalar(conn, "SELECT payload FROM raw.sedia_topic WHERE _file_id = :id AND _row_num = 1", id=file_id)
    first = json.loads(fixture_bytes("sedia_search.json"))["results"][0]
    assert stored == first


def test_raw_keeps_duplicates_that_core_collapses(conn: Connection, land) -> None:
    # sedia_search.json has one record twice: raw is the file, core is the data
    file_id = land(CONTRACTS["sedia"], "sedia_search.json")
    sql = (
        "SELECT count(*), count(DISTINCT payload -> 'metadata' -> 'identifier' ->> 0) "
        "FROM raw.sedia_topic WHERE _file_id = :id"
    )
    assert tuple(conn.execute(text(sql), {"id": file_id}).one()) == (12, 11)
    assert core_count(conn, "core.nabor", file_id) == 11


def test_rejected_row_keeps_reason_position_and_record(conn: Connection, land) -> None:
    file_id = land(CONTRACTS["xlsx"], "xlsx_regionalne.xlsx")
    rows = conn.execute(
        text("SELECT table_name, row_num, reason, payload FROM ops.rejected_rows WHERE file_id = :id"), {"id": file_id}
    ).all()
    assert {row.table_name for row in rows} == {"core.nabor"}
    assert {row.reason for row in rows} == {"tytul is empty"}
    assert all(row.payload["_sheet"] and row.payload["_row"] for row in rows)


def test_second_run_updates_in_place(conn: Connection, land) -> None:
    contract = CONTRACTS["portal"]
    land(contract, "portal_calls.html", run_id="run-1", landed_at="2026-11-22T12:00:00+00:00")
    before = conn.execute(text("SELECT numer_naboru, _row_hash FROM core.nabor WHERE zrodlo = 'portal' ORDER BY 1")).all()

    second = land(contract, fixture_bytes("portal_calls.html") + b"<!-- changed bytes, same content -->", run_id="run-2",
                  landed_at="2026-11-23T12:00:00+00:00")

    after = conn.execute(
        text("SELECT numer_naboru, _row_hash, ostatni_run_id, ostatnio_widziany FROM core.nabor WHERE zrodlo = 'portal' ORDER BY 1")
    ).all()
    assert [(r.numer_naboru, r._row_hash) for r in after] == [tuple(r) for r in before]
    assert {r.ostatni_run_id for r in after} == {"run-2"}
    assert {r.ostatnio_widziany.isoformat() for r in after} == {"2026-11-23T12:00:00+00:00"}
    assert core_count(conn, "core.nabor", second) == len(after)


def test_changed_content_changes_the_hash(conn: Connection, land) -> None:
    contract = CONTRACTS["sedia"]
    document = json.loads(fixture_bytes("sedia_search.json"))
    land(contract, json.dumps(document).encode())
    identifier = document["results"][0]["metadata"]["identifier"][0]
    key = f"sedia:{identifier}"
    before = scalar(conn, "SELECT _row_hash FROM core.nabor WHERE numer_naboru = :n", n=key)

    document["results"][0]["metadata"]["title"] = ["A completely new title"]
    land(contract, json.dumps(document).encode(), run_id="run-2")

    row = conn.execute(text("SELECT _row_hash, tytul FROM core.nabor WHERE numer_naboru = :n"), {"n": key}).one()
    assert row.tytul == "A completely new title"
    assert row._row_hash != before


def test_last_duplicate_wins_in_core(conn: Connection, land) -> None:
    contract = CONTRACTS["sedia"]
    document = json.loads(fixture_bytes("sedia_search.json"))
    first = document["results"][0]
    twin = json.loads(json.dumps(first))
    twin["metadata"]["title"] = ["The later twin"]
    document["results"] = [first, twin]
    land(contract, json.dumps(document).encode())
    title = scalar(conn, "SELECT tytul FROM core.nabor WHERE numer_naboru = :n", n=f"sedia:{first['metadata']['identifier'][0]}")
    assert title == "The later twin"


def test_empty_file_is_rejected_and_leaves_nothing(conn: Connection, land) -> None:
    contract = CONTRACTS["sedia"]
    before = scalar(conn, "SELECT count(*) FROM raw.sedia_topic")
    with pytest.raises(RejectedFile, match="min_rows"):
        land(contract, json.dumps({"results": []}).encode())
    assert scalar(conn, "SELECT count(*) FROM raw.sedia_topic") == before


def test_file_with_too_many_bad_rows_leaves_no_raw_rows(conn: Connection, land) -> None:
    contract = CONTRACTS["sedia"]
    records = json.loads(fixture_bytes("sedia_search.json"))["results"][:5]
    for record in records[:3]:
        record["metadata"]["identifier"] = []
    before = scalar(conn, "SELECT count(*) FROM raw.sedia_topic")
    with pytest.raises(RejectedFile, match="rows rejected"):
        land(contract, json.dumps({"results": records}).encode())
    assert scalar(conn, "SELECT count(*) FROM raw.sedia_topic") == before


def test_passthrough_contract_stops_at_raw(conn: Connection, land) -> None:
    contract = Contract(
        source="probe_passthrough",
        format="jsonl",
        raw_table="raw.xlsx_row",
        raw_mode="jsonb",
        passthrough=True,
        parser=ParserSpec(),
        path="contracts/probe_passthrough.yaml",
        sha256="0" * 64,
    )
    file_id = land(contract, b'{"a": 1}\n{"a": 2}\n')
    assert scalar(conn, "SELECT status FROM ops.files WHERE id = :id", id=file_id) == "RAW_LOADED"
    assert scalar(conn, "SELECT rows_parsed FROM ops.files WHERE id = :id", id=file_id) == 2
    assert scalar(conn, "SELECT count(*) FROM raw.xlsx_row WHERE _file_id = :id", id=file_id) == 2


def test_raw_table_name_is_validated() -> None:
    from app.core.db_load import load_raw

    with pytest.raises(ValueError):
        load_raw(None, "raw.x; DROP TABLE core.nabor", 1, [{}])


def test_every_contract_has_its_raw_table(conn: Connection) -> None:
    for contract in CONTRACTS.values():
        schema, table = contract.raw_table.split(".")
        assert scalar(conn, "SELECT to_regclass(:name) IS NOT NULL", name=f"{schema}.{table}"), contract.source
