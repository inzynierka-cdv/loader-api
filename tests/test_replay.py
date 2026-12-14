"""Replay (scripts/replay.py): silver rebuilt from bronze with the current contract, newest file last."""

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import Connection, text

from app.core.processing import RejectedFile
from app.core.registry import CONTRACTS
from scripts.replay import RawFiles, Unavailable, latest_batch, loaded_files, replay_file
from tests.conftest import fixture_bytes

LANDED = "2026-11-22T12:00:00+00:00"
FIXTURES = Path(__file__).parent / "fixtures"


def _as_ingest_left_it(conn: Connection, file_id: int, landed_at: str = LANDED) -> None:
    """What process_file stores about a file, so that replay sees the same `$.file` as the first load."""
    conn.execute(
        text(
            "UPDATE ops.files SET status = 'PUBLISHED', landed_at = CAST(:landed AS timestamptz), "
            "object_metadata = CAST(:meta AS jsonb) WHERE id = :id"
        ),
        {"id": file_id, "landed": landed_at, "meta": json.dumps({"run_id": "run-1"})},
    )


def _file(conn: Connection, file_id: int, source: str = "sedia"):
    return next(file for file in loaded_files(conn, source) if file["id"] == file_id)


def _parsed_by_an_older_parser(conn: Connection, file_id: int) -> None:
    """Bronze as an older layout left it: Polish keys, loaded a day earlier."""
    conn.execute(
        text(
            "UPDATE bronze.xlsx_row SET _ingested_at = _ingested_at - interval '1 day', "
            "payload = (payload - 'name') || jsonb_build_object('nazwa', payload -> 'name') WHERE _file_id = :id"
        ),
        {"id": file_id},
    )


def test_replay_applies_the_current_contract_to_rows_built_by_an_older_one(conn: Connection, land) -> None:
    file_id = land(CONTRACTS["sedia"], "sedia_search.json")
    _as_ingest_left_it(conn, file_id)
    # What an older contract left: no eligibility text, a different contract hash
    conn.execute(text("UPDATE silver.call SET eligibility_text = NULL WHERE _file_id = :id"), {"id": file_id})
    conn.execute(text("UPDATE ops.files SET contract_sha256 = NULL WHERE id = :id"), {"id": file_id})
    rows_before = conn.execute(text("SELECT count(*) FROM silver.call WHERE source = 'sedia'")).scalar_one()

    counts = replay_file(conn, CONTRACTS["sedia"], _file(conn, file_id))

    assert counts == {"rows": 11, "rejected": 0, "orphans": 0}
    assert conn.execute(text("SELECT count(*) FROM silver.call WHERE source = 'sedia'")).scalar_one() == rows_before
    filled = conn.execute(
        text("SELECT count(*) FROM silver.call WHERE _file_id = :id AND eligibility_text IS NOT NULL"), {"id": file_id}
    ).scalar_one()
    assert filled > 0
    sha = conn.execute(text("SELECT contract_sha256 FROM ops.files WHERE id = :id"), {"id": file_id}).scalar_one()
    assert sha == CONTRACTS["sedia"].sha256


def test_files_replay_in_landing_order_so_the_newest_wins(conn: Connection, land) -> None:
    document = json.loads(fixture_bytes("sedia_search.json"))
    newer = json.loads(json.dumps(document))
    first = newer["results"][0]
    first["metadata"]["callTitle"] = ["Renamed call"]
    number = f"sedia:{first['metadata']['identifier'][0]}"

    old_id = land(CONTRACTS["sedia"], json.dumps(document).encode(), landed_at=LANDED)
    new_id = land(CONTRACTS["sedia"], json.dumps(newer).encode(), landed_at="2026-11-23T12:00:00+00:00")
    _as_ingest_left_it(conn, old_id)
    _as_ingest_left_it(conn, new_id, "2026-11-23T12:00:00+00:00")

    order = [file["id"] for file in loaded_files(conn, "sedia") if file["id"] in (old_id, new_id)]
    assert order == [old_id, new_id]
    for file_id in order:
        replay_file(conn, CONTRACTS["sedia"], _file(conn, file_id))

    title = conn.execute(text("SELECT title FROM silver.call WHERE call_number = :n"), {"n": number}).scalar_one()
    assert title == "Renamed call"


def test_bronze_from_an_older_parser_needs_a_reparse(conn: Connection, land) -> None:
    file_id = land(CONTRACTS["xlsx"], "xlsx_krajowe.xlsx")
    _as_ingest_left_it(conn, file_id)
    _parsed_by_an_older_parser(conn, file_id)

    with pytest.raises(RejectedFile), conn.begin_nested():
        replay_file(conn, CONTRACTS["xlsx"], _file(conn, file_id, "xlsx"))


def test_reparse_reads_the_landed_file_found_by_its_content(conn: Connection, land) -> None:
    content = fixture_bytes("xlsx_krajowe.xlsx")
    file_id = land(CONTRACTS["xlsx"], content)
    _as_ingest_left_it(conn, file_id)
    conn.execute(
        text("UPDATE ops.files SET sha256 = :sha WHERE id = :id"),
        {"sha": hashlib.sha256(content).hexdigest(), "id": file_id},
    )
    _parsed_by_an_older_parser(conn, file_id)
    batches = text("SELECT count(DISTINCT _ingested_at) FROM bronze.xlsx_row WHERE _file_id = :id")

    counts = replay_file(conn, CONTRACTS["xlsx"], _file(conn, file_id, "xlsx"), RawFiles([FIXTURES]))

    assert counts["rows"] == 52
    # The new parse is a second batch of the same file: the older one stays as it was
    assert conn.execute(batches, {"id": file_id}).scalar_one() == 2
    assert "name" in latest_batch(conn, CONTRACTS["xlsx"], file_id)[0]
    # Parsing again to the same records adds nothing
    replay_file(conn, CONTRACTS["xlsx"], _file(conn, file_id, "xlsx"), RawFiles([FIXTURES]))
    assert conn.execute(batches, {"id": file_id}).scalar_one() == 2


def test_reparse_without_the_landed_file_is_reported(conn: Connection, land, tmp_path: Path) -> None:
    file_id = land(CONTRACTS["xlsx"], "xlsx_krajowe.xlsx")
    _as_ingest_left_it(conn, file_id)
    with pytest.raises(Unavailable):
        replay_file(conn, CONTRACTS["xlsx"], _file(conn, file_id, "xlsx"), RawFiles([tmp_path]))


def test_a_row_the_contract_no_longer_builds_is_an_orphan(conn: Connection, land) -> None:
    file_id = land(CONTRACTS["xlsx"], "xlsx_krajowe.xlsx")
    _as_ingest_left_it(conn, file_id)
    # The same call under the key an older contract gave it (a constant of the key changed since)
    conn.execute(
        text(
            "INSERT INTO silver.call (call_number, source, url, title, last_run_id, last_seen_at, _file_id, _row_hash) "
            "SELECT 'xlsx:old-key', source, url, title, last_run_id, last_seen_at, _file_id, _row_hash "
            "FROM silver.call WHERE _file_id = :id LIMIT 1"
        ),
        {"id": file_id},
    )
    exists = text("SELECT count(*) FROM silver.call WHERE call_number = 'xlsx:old-key'")

    kept = replay_file(conn, CONTRACTS["xlsx"], _file(conn, file_id, "xlsx"))
    assert kept["orphans"] == 1 and conn.execute(exists).scalar_one() == 1

    dropped = replay_file(conn, CONTRACTS["xlsx"], _file(conn, file_id, "xlsx"), drop_orphans=True)
    assert dropped["orphans"] == 1 and conn.execute(exists).scalar_one() == 0
