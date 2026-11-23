import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.core.processing import RejectedFile
from app.handlers import new_file
from app.subscriber import make_callback


def message(**attributes: str) -> SimpleNamespace:
    return SimpleNamespace(attributes=attributes, message_id="m-1")


GOOD = {
    "eventType": "OBJECT_FINALIZE",
    "bucketId": "bucket",
    "objectId": "landing/govpl/2026-11-22/file.html",
    "objectGeneration": "123",
}


class TestHandleMessage:
    def test_new_object_is_processed_for_the_source_in_its_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = []
        monkeypatch.setattr(new_file, "process_file", lambda *args: calls.append(args))
        new_file.handle_message(message(**GOOD))
        assert calls == [("bucket", "landing/govpl/2026-11-22/file.html", "123", "govpl")]

    @pytest.mark.parametrize(
        "change",
        [
            {"eventType": "OBJECT_DELETE"},
            {"objectId": "quarantine/govpl/2026-11-22/file.html"},
            {"objectId": "landing/govpl/file.html"},
            {"objectId": "landing/govpl/2026-11-22/dir/file.html"},
            {"objectGeneration": ""},
            {"bucketId": ""},
        ],
        ids=["delete", "quarantine", "no_date", "nested", "no_generation", "no_bucket"],
    )
    def test_everything_else_is_ignored(self, monkeypatch: pytest.MonkeyPatch, change: dict[str, str]) -> None:
        calls = []
        monkeypatch.setattr(new_file, "process_file", lambda *args: calls.append(args))
        new_file.handle_message(message(**GOOD | change))
        assert calls == []


class TestFileMeta:
    LANDED = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)

    def test_ingest_metadata_is_exposed_as_it_is(self) -> None:
        meta = new_file.file_meta("b", "landing/x/d/f", "5", 9, {"run_id": "run-7", "source_url": "https://x.pl"}, self.LANDED)
        assert meta["run_id"] == "run-7"
        assert meta["source_url"] == "https://x.pl"
        assert (meta["file_id"], meta["generation"], meta["bucket"]) == (9, "5", "b")
        assert meta["landed_at"] == "2026-11-22T12:00:00+00:00"

    def test_file_without_metadata_stands_in_for_its_run_and_url(self) -> None:
        meta = new_file.file_meta("b", "landing/x/d/f", "5", 9, {}, self.LANDED)
        assert meta["run_id"] == "file-9"
        assert meta["source_url"] == "gs://b/landing/x/d/f"

    def test_json_serialisable(self) -> None:
        json.dumps(new_file.file_meta("b", "p", "1", 1, {"run_id": "r"}, self.LANDED))


class TestPrepare:
    def test_unparsable_file_is_rejected_before_any_transaction(self) -> None:
        from app.core.registry import CONTRACTS

        with pytest.raises(RejectedFile):
            new_file._prepare(CONTRACTS["sedia"], b"{not json", {"file_id": 1})

    def test_manifest_that_is_not_json_is_rejected(self) -> None:
        from app.core.registry import CONTRACTS

        with pytest.raises(RejectedFile, match="Invalid JSON"):
            new_file._prepare(CONTRACTS["parp_nabory"], b"nope", {"file_id": 1})


class TestSubscriberCallback:
    def test_ack_after_the_handler_returns(self) -> None:
        events = []
        msg = SimpleNamespace(message_id="m", ack=lambda: events.append("ack"), nack=lambda: events.append("nack"))
        make_callback(lambda m: events.append("handled"))(msg)
        assert events == ["handled", "ack"]

    def test_nack_when_the_handler_fails(self) -> None:
        events = []
        msg = SimpleNamespace(message_id="m", ack=lambda: events.append("ack"), nack=lambda: events.append("nack"))

        def failing(_: object) -> None:
            raise RuntimeError("boom")

        make_callback(failing)(msg)
        assert events == ["nack"]
