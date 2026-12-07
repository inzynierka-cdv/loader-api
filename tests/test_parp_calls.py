import copy
import json
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DataError, IntegrityError

from app.core.contracts import load_contracts
from app.core.processing import RejectedFile, load_file
from app.db.session import engine

CONTRACT = load_contracts()["parp_calls"]
MANIFEST = json.loads(Path(__file__).with_name("fixtures").joinpath("parp_calls_smart_path.json").read_text())
REGULAMIN = "Regulamin wyboru projektów"


@pytest.fixture
def conn() -> Iterator[Connection]:
    # Everything rolls back, so the tests leave the dev database untouched
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@pytest.fixture
def manifest() -> dict:
    result = copy.deepcopy(MANIFEST)
    result["key"]["call_number"] = f"FENG.01.01-IP.02-{uuid.uuid4().int % 1000:03d}/{uuid.uuid4().int % 100:02d}"
    return result


def load(conn: Connection, manifest: dict) -> None:
    file_id = conn.execute(
        text(
            "INSERT INTO ops.files (source, bucket, path, generation) "
            "VALUES ('parp_calls', 'test', :path, '1') RETURNING id"
        ),
        {"path": str(uuid.uuid4())},
    ).scalar_one()
    with conn.begin_nested():
        load_file(conn, file_id, CONTRACT, manifest)


def rows(conn: Connection, table: str, manifest: dict, *columns: str) -> list[tuple]:
    return [
        tuple(row)
        for row in conn.execute(
            text(f"SELECT {', '.join(columns)} FROM {table} WHERE call_number = :n ORDER BY 1, 2"),
            {"n": manifest["key"]["call_number"]},
        )
    ]


def next_run(manifest: dict, fetched_at: str) -> dict:
    result = copy.deepcopy(manifest)
    result["fetched_at"] = fetched_at
    return result


def test_manifest_lands_in_raw_and_core(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    assert rows(conn, "silver.call", manifest, "institution_code", "source") == [("PARP", "parp_calls")]
    assert rows(conn, "silver.document", manifest, "title", "doc_type", "download_status") == [
        ("Kryteria wyboru projektów", "selection_criteria", "ok"),
        ("Model finansowy", "financial_model", "download_failed"),
        (REGULAMIN, "rules", "ok"),
    ]
    assert len(rows(conn, "silver.document_version", manifest, "sha256", "valid_to")) == 2
    assert len(rows(conn, "silver.announcement", manifest, "url", "title")) == 1
    count = conn.execute(
        text("SELECT count(*) FROM bronze.parp_calls_manifest WHERE payload -> 'key' ->> 'call_number' = :n"),
        {"n": manifest["key"]["call_number"]},
    ).scalar_one()
    assert count == 1


def test_missing_document_is_deactivated_only_in_its_own_nabor(conn: Connection, manifest: dict) -> None:
    other = copy.deepcopy(manifest)
    other["key"]["call_number"] = "FENG.01.01-IP.02-999/99"
    load(conn, manifest)
    load(conn, other)

    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["documents"] = [d for d in second["documents"] if d["title"] != "Model finansowy"]
    load(conn, second)

    assert ("Model finansowy", False) in rows(conn, "silver.document", manifest, "title", "is_active")
    assert all(active for _, active in rows(conn, "silver.document", other, "title", "is_active"))


def test_returning_document_is_reactivated(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["documents"] = [d for d in second["documents"] if d["title"] != "Model finansowy"]
    load(conn, second)
    load(conn, next_run(manifest, "2026-11-04T06:00:00Z"))
    assert all(active for _, active in rows(conn, "silver.document", manifest, "title", "is_active"))


def test_changed_hash_creates_a_new_version(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["documents"][0]["sha256"] = "3" * 64
    load(conn, second)

    versions = rows(conn, "silver.document_version", manifest, "title", "sha256", "valid_to IS NULL")
    assert (REGULAMIN, "1" * 64, False) in versions
    assert (REGULAMIN, "3" * 64, True) in versions


def test_same_hash_keeps_the_version(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    load(conn, next_run(manifest, "2026-11-03T06:00:00Z"))
    assert len(rows(conn, "silver.document_version", manifest, "title", "sha256")) == 2


def test_hash_coming_back_opens_a_new_episode(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["documents"][0]["sha256"] = "3" * 64
    load(conn, second)
    load(conn, next_run(manifest, "2026-11-04T06:00:00Z"))

    versions = conn.execute(
        text(
            "SELECT sha256, valid_from, valid_to FROM silver.document_version "
            "WHERE call_number = :n AND title = :t ORDER BY valid_from"
        ),
        {"n": manifest["key"]["call_number"], "t": REGULAMIN},
    ).all()
    assert [row.sha256 for row in versions] == ["1" * 64, "3" * 64, "1" * 64]
    assert versions[0].valid_to == versions[1].valid_from
    assert versions[1].valid_to == versions[2].valid_from
    assert versions[2].valid_to is None
    assert versions[2].valid_from.isoformat() == "2026-11-04T06:00:00+00:00"
    assert all(row.valid_to is None or row.valid_to >= row.valid_from for row in versions)


def test_older_manifest_does_not_overwrite_core(conn: Connection, manifest: dict) -> None:
    load(conn, next_run(manifest, "2026-11-05T06:00:00Z"))
    stale = next_run(manifest, "2026-11-01T06:00:00Z")
    stale["call"]["title"] = "Tytul ze starego przebiegu"
    load(conn, stale)

    stored = rows(conn, "silver.call", manifest, "title", "last_seen_at")
    assert stored == [("Ścieżka SMART", _seen("2026-11-05T06:00:00+00:00"))]
    statuses = conn.execute(
        text(
            "SELECT f.status FROM ops.files f "
            "JOIN bronze.parp_calls_manifest r ON r._file_id = f.id "
            "WHERE r.payload -> 'key' ->> 'call_number' = :n"
        ),
        {"n": manifest["key"]["call_number"]},
    ).scalars().all()
    assert sorted(statuses) == ["CORE_MERGED", "CORE_MERGED"]


def test_older_manifest_does_not_drop_documents(conn: Connection, manifest: dict) -> None:
    load(conn, next_run(manifest, "2026-11-05T06:00:00Z"))
    before = rows(conn, "silver.document", manifest, "title", "is_active")
    stale = next_run(manifest, "2026-11-01T06:00:00Z")
    stale["documents"] = stale["documents"][:1]
    load(conn, stale)
    assert rows(conn, "silver.document", manifest, "title", "is_active") == before


def _seen(value: str):
    from datetime import datetime

    return datetime.fromisoformat(value)


def test_download_error_keeps_the_last_good_version(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["documents"][0] |= {"sha256": None, "status": "download_failed", "error": "HTTP 500"}
    load(conn, second)

    document = conn.execute(
        text("SELECT download_status, error, current_sha256 FROM silver.document WHERE call_number = :n AND title = :t"),
        {"n": manifest["key"]["call_number"], "t": REGULAMIN},
    ).one()
    assert tuple(document) == ("download_failed", "HTTP 500", "1" * 64)
    assert (REGULAMIN, "1" * 64, True) in rows(conn, "silver.document_version", manifest, "title", "sha256", "valid_to IS NULL")


def test_seen_columns_do_not_count_as_a_change(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    before = rows(conn, "silver.call", manifest, "_row_hash", "title")
    load(conn, next_run(manifest, "2026-11-03T06:00:00Z"))
    assert rows(conn, "silver.call", manifest, "_row_hash", "title") == before


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m["key"].pop("call_number"),
        lambda m: m["key"].update(call_number="zly-numer"),
        lambda m: m.update(documents=[]),
        lambda m: m.update(manifest_version=2),
    ],
    ids=["no_number", "bad_number", "no_documents", "unknown_version"],
)
def test_rejected_manifests(conn: Connection, manifest: dict, change) -> None:
    change(manifest)
    with pytest.raises(RejectedFile):
        load(conn, manifest)


def test_rejects_big_drop_of_documents(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["documents"] = second["documents"][:1]
    with pytest.raises(RejectedFile):
        load(conn, second)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda m: m["key"].update(institution="NIEZNANA"), IntegrityError),
        (lambda m: m["call"].update(closes_at="2020-01-01T00:00:00Z"), IntegrityError),
        (lambda m: m["documents"][0].update(gcs_path=None), IntegrityError),
        (lambda m: m["call"].update(opens_at="nie-data"), DataError),
    ],
    ids=["unknown_institution", "end_before_start", "ok_without_gcs_path", "bad_date"],
)
def test_database_rejects_invalid_data(conn: Connection, manifest: dict, change, error) -> None:
    change(manifest)
    with pytest.raises(error):
        load(conn, manifest)
