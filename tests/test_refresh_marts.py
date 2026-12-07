import json
import uuid
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.db.session import engine
from app.handlers import refresh_marts as handler

# These tests commit: the refresh runs on its own connection and takes a session lock. They clean up after
# themselves, but they do publish any file that happens to wait in CORE_MERGED in the dev database.


@pytest.fixture
def last_run_id() -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT coalesce(max(id), 0) FROM ops.runs")).scalar_one()


@pytest.fixture
def merged_file() -> Iterator[int]:
    with engine.begin() as conn:
        file_id = conn.execute(
            text(
                "INSERT INTO ops.files (source, bucket, path, generation, status, merged_at) "
                "VALUES ('portal', 't', :p, '1', 'CORE_MERGED', now() - interval '1 minute') RETURNING id"
            ),
            {"p": str(uuid.uuid4())},
        ).scalar_one()
    yield file_id
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM ops.files WHERE id = :id"), {"id": file_id})


def runs_after(run_id: int) -> list:
    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT id, kind, status, finished_at, details FROM ops.runs WHERE id > :id ORDER BY id"), {"id": run_id}
        ).all()
        conn.execute(text("DELETE FROM ops.runs WHERE id > :id"), {"id": run_id})
    return rows


def status_of(file_id: int) -> str:
    with engine.connect() as conn:
        return conn.execute(text("SELECT status FROM ops.files WHERE id = :id"), {"id": file_id}).scalar_one()


def test_refresh_publishes_merged_files_and_records_the_run(merged_file: int, last_run_id: int) -> None:
    result = handler.refresh_marts()

    assert result["status"] == "SUCCESS"
    assert result["marts"] == [
        "mart_checklist",
        "mart_criterion",
        "mart_offer",
        "mart_offer_history",
        "mart_offers",
        "mart_tenders",
    ]
    assert status_of(merged_file) == "PUBLISHED"
    (run,) = runs_after(last_run_id)
    assert (run.kind, run.status) == ("refresh_marts", "SUCCESS")
    assert run.finished_at is not None
    assert run.details["marts"] == [
        "mart_checklist",
        "mart_criterion",
        "mart_offer",
        "mart_offer_history",
        "mart_offers",
        "mart_tenders",
    ]
    assert run.details["files_published"] >= 1


def test_files_that_are_not_merged_stay_as_they_are(last_run_id: int) -> None:
    with engine.begin() as conn:
        file_id = conn.execute(
            text(
                "INSERT INTO ops.files (source, bucket, path, generation, status) "
                "VALUES ('portal', 't', :p, '1', 'QUARANTINED') RETURNING id"
            ),
            {"p": str(uuid.uuid4())},
        ).scalar_one()
    try:
        handler.refresh_marts()
        assert status_of(file_id) == "QUARANTINED"
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM ops.files WHERE id = :id"), {"id": file_id})
        runs_after(last_run_id)


def test_second_refresh_while_one_is_running_is_skipped(merged_file: int, last_run_id: int) -> None:
    with engine.connect() as holder:
        holder.exec_driver_sql("SELECT pg_advisory_lock(hashtext('refresh_marts'))")
        try:
            assert handler.refresh_marts() == {"status": "SKIPPED"}
        finally:
            holder.exec_driver_sql("SELECT pg_advisory_unlock(hashtext('refresh_marts'))")

    assert status_of(merged_file) == "CORE_MERGED"
    (run,) = runs_after(last_run_id)
    assert (run.status, run.details) == ("SKIPPED", {"reason": "locked"})


def test_lock_is_released_after_a_refresh(last_run_id: int) -> None:
    handler.refresh_marts()
    assert handler.refresh_marts()["status"] == "SUCCESS"
    assert [run.status for run in runs_after(last_run_id)] == ["SUCCESS", "SUCCESS"]


def test_missing_mart_fails_the_run_and_publishes_nothing(
    monkeypatch: pytest.MonkeyPatch, merged_file: int, last_run_id: int
) -> None:
    monkeypatch.setattr(handler, "declared_marts", lambda: ["mart_offers", "mart_does_not_exist"])
    with pytest.raises(RuntimeError, match="does not exist"):
        handler.refresh_marts()

    assert status_of(merged_file) == "CORE_MERGED"
    (run,) = runs_after(last_run_id)
    assert run.status == "FAILED"
    assert "mart_does_not_exist" in run.details["error"]
    # A failed run must not keep the lock
    monkeypatch.undo()
    assert handler.refresh_marts()["status"] == "SUCCESS"
    runs_after(last_run_id)


def test_declared_marts_come_from_the_contracts() -> None:
    assert handler.declared_marts() == [
        "mart_checklist",
        "mart_criterion",
        "mart_offer",
        "mart_offer_history",
        "mart_offers",
        "mart_tenders",
    ]


def test_mart_names_are_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.registry import CONTRACTS

    monkeypatch.setattr(CONTRACTS["portal"], "marts", ["mart_offers; DROP TABLE silver.call"])
    with pytest.raises(ValueError, match="Invalid mart name"):
        handler.declared_marts()


class TestCommands:
    @staticmethod
    def message(data: bytes) -> SimpleNamespace:
        return SimpleNamespace(data=data, message_id="m-1")

    def test_refresh_command(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = []
        monkeypatch.setattr(handler, "refresh_marts", lambda: calls.append(1))
        handler.handle_command(self.message(json.dumps({"cmd": "refresh_marts"}).encode()))
        assert calls == [1]

    @pytest.mark.parametrize("data", [b'{"cmd": "drop_everything"}', b"not json", b"[]", b"{}", b""])
    def test_anything_else_is_ignored(self, monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
        calls = []
        monkeypatch.setattr(handler, "refresh_marts", lambda: calls.append(1))
        handler.handle_command(self.message(data))
        assert calls == []
