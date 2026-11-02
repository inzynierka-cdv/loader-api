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

CONTRACT = load_contracts()["parp_nabory"]
MANIFEST = json.loads(Path(__file__).with_name("fixtures").joinpath("parp_nabory_sciezka_smart.json").read_text())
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
    result["klucz"]["numer_naboru"] = f"FENG.01.01-IP.02-{uuid.uuid4().int % 1000:03d}/{uuid.uuid4().int % 100:02d}"
    return result


def load(conn: Connection, manifest: dict) -> None:
    file_id = conn.execute(
        text(
            "INSERT INTO ops.files (source, bucket, path, generation) "
            "VALUES ('parp_nabory', 'test', :path, '1') RETURNING id"
        ),
        {"path": str(uuid.uuid4())},
    ).scalar_one()
    with conn.begin_nested():
        load_file(conn, file_id, CONTRACT, manifest)


def rows(conn: Connection, table: str, manifest: dict, *columns: str) -> list[tuple]:
    return [
        tuple(row)
        for row in conn.execute(
            text(f"SELECT {', '.join(columns)} FROM {table} WHERE numer_naboru = :n ORDER BY 1, 2"),
            {"n": manifest["klucz"]["numer_naboru"]},
        )
    ]


def next_run(manifest: dict, pobrano_at: str) -> dict:
    result = copy.deepcopy(manifest)
    result["pobrano_at"] = pobrano_at
    return result


def test_manifest_lands_in_raw_and_core(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    assert rows(conn, "core.nabor", manifest, "instytucja_kod", "zrodlo") == [("PARP", "parp_nabory")]
    assert rows(conn, "core.dokument", manifest, "tytul", "typ", "status_pobrania") == [
        ("Kryteria wyboru projektów", "kryteria", "ok"),
        ("Model finansowy", "model_finansowy", "blad_pobrania"),
        (REGULAMIN, "regulamin", "ok"),
    ]
    assert len(rows(conn, "core.dokument_wersja", manifest, "sha256", "valid_to")) == 2
    assert len(rows(conn, "core.komunikat", manifest, "url", "tytul")) == 1
    count = conn.execute(
        text("SELECT count(*) FROM raw.parp_nabory_manifest WHERE payload -> 'klucz' ->> 'numer_naboru' = :n"),
        {"n": manifest["klucz"]["numer_naboru"]},
    ).scalar_one()
    assert count == 1


def test_missing_document_is_deactivated_only_in_its_own_nabor(conn: Connection, manifest: dict) -> None:
    other = copy.deepcopy(manifest)
    other["klucz"]["numer_naboru"] = "FENG.01.01-IP.02-999/99"
    load(conn, manifest)
    load(conn, other)

    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["dokumenty"] = [d for d in second["dokumenty"] if d["tytul"] != "Model finansowy"]
    load(conn, second)

    assert ("Model finansowy", False) in rows(conn, "core.dokument", manifest, "tytul", "is_active")
    assert all(active for _, active in rows(conn, "core.dokument", other, "tytul", "is_active"))


def test_returning_document_is_reactivated(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["dokumenty"] = [d for d in second["dokumenty"] if d["tytul"] != "Model finansowy"]
    load(conn, second)
    load(conn, next_run(manifest, "2026-11-04T06:00:00Z"))
    assert all(active for _, active in rows(conn, "core.dokument", manifest, "tytul", "is_active"))


def test_changed_hash_creates_a_new_version(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["dokumenty"][0]["sha256"] = "3" * 64
    load(conn, second)

    versions = rows(conn, "core.dokument_wersja", manifest, "tytul", "sha256", "valid_to IS NULL")
    assert (REGULAMIN, "1" * 64, False) in versions
    assert (REGULAMIN, "3" * 64, True) in versions


def test_same_hash_keeps_the_version(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    load(conn, next_run(manifest, "2026-11-03T06:00:00Z"))
    assert len(rows(conn, "core.dokument_wersja", manifest, "tytul", "sha256")) == 2


def test_hash_coming_back_reopens_its_version(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["dokumenty"][0]["sha256"] = "3" * 64
    load(conn, second)
    load(conn, next_run(manifest, "2026-11-04T06:00:00Z"))

    versions = rows(conn, "core.dokument_wersja", manifest, "tytul", "sha256", "valid_to IS NULL")
    assert (REGULAMIN, "1" * 64, True) in versions
    assert (REGULAMIN, "3" * 64, False) in versions


def test_download_error_keeps_the_last_good_version(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    second = next_run(manifest, "2026-11-03T06:00:00Z")
    second["dokumenty"][0] |= {"sha256": None, "status": "blad_pobrania", "blad": "HTTP 500"}
    load(conn, second)

    document = conn.execute(
        text("SELECT status_pobrania, blad, aktualny_sha256 FROM core.dokument WHERE numer_naboru = :n AND tytul = :t"),
        {"n": manifest["klucz"]["numer_naboru"], "t": REGULAMIN},
    ).one()
    assert tuple(document) == ("blad_pobrania", "HTTP 500", "1" * 64)
    assert (REGULAMIN, "1" * 64, True) in rows(conn, "core.dokument_wersja", manifest, "tytul", "sha256", "valid_to IS NULL")


def test_seen_columns_do_not_count_as_a_change(conn: Connection, manifest: dict) -> None:
    load(conn, manifest)
    before = rows(conn, "core.nabor", manifest, "_row_hash", "tytul")
    load(conn, next_run(manifest, "2026-11-03T06:00:00Z"))
    assert rows(conn, "core.nabor", manifest, "_row_hash", "tytul") == before


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m["klucz"].pop("numer_naboru"),
        lambda m: m["klucz"].update(numer_naboru="zly-numer"),
        lambda m: m.update(dokumenty=[]),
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
    second["dokumenty"] = second["dokumenty"][:1]
    with pytest.raises(RejectedFile):
        load(conn, second)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda m: m["klucz"].update(instytucja="NIEZNANA"), IntegrityError),
        (lambda m: m["nabor"].update(nabor_do="2020-01-01T00:00:00Z"), IntegrityError),
        (lambda m: m["dokumenty"][0].update(gcs_path=None), IntegrityError),
        (lambda m: m["nabor"].update(nabor_od="nie-data"), DataError),
    ],
    ids=["unknown_institution", "end_before_start", "ok_without_gcs_path", "bad_date"],
)
def test_database_rejects_invalid_data(conn: Connection, manifest: dict, change, error) -> None:
    change(manifest)
    with pytest.raises(error):
        load(conn, manifest)
