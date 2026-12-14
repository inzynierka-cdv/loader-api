"""Call pages (migration 012, contracts/call_page.yaml): land a page, join it to its call, feed it onward.

Ingest lands each page under the source call_page with `source_url` set to the URL the loader listed, so
these tests land pages the same way, with the call's URL in the file's metadata.
"""

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Connection, text

from app.core.page_targets import TARGET_LISTS, publish_targets, targets
from app.core.parsers import parse_records
from app.core.processing import load_records
from app.core.registry import CONTRACTS
from app.db.session import engine
from app.handlers import refresh_marts as handler
from tests.conftest import file_meta, fixture_bytes

PAGE = fixture_bytes("call_page.html")
CALL_PAGES = next(target_list for target_list in TARGET_LISTS if target_list.name == "call_page")


def page_targets(conn: Connection) -> list[str]:
    return targets(conn, CALL_PAGES)


def land_page(conn: Connection, url: str, content: bytes = PAGE, landed_at: str = "2026-11-22T12:00:00+00:00") -> int:
    contract = CONTRACTS["call_page"]
    file_id = conn.execute(
        text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('call_page', 'test', :p, '1') RETURNING id"),
        {"p": str(uuid.uuid4())},
    ).scalar_one()
    records = parse_records(contract, content, url)
    with conn.begin_nested():
        load_records(conn, file_id, contract, records, file_meta(file_id, landed_at=landed_at) | {"source_url": url})
    return file_id


def add_call(
    conn: Connection, url: str, canonical_url: str | None = None, closes_at: str | None = None, title: str = "Nabór"
) -> str:
    number = f"xlsx:{uuid.uuid4()}"
    file_id = conn.execute(
        text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('t', 't', :p, '1') RETURNING id"),
        {"p": str(uuid.uuid4())},
    ).scalar_one()
    conn.execute(
        text(
            "INSERT INTO silver.call (call_number, source, url, canonical_url, title, closes_at, last_run_id, "
            "last_seen_at, _file_id, _row_hash) VALUES (:n, 'xlsx', :u, :c, :t, CAST(:closes AS timestamptz), 'r', "
            "now(), :f, 'h')"
        ),
        {"n": number, "u": url, "c": canonical_url, "t": title, "closes": closes_at, "f": file_id},
    )
    return number


def page_of(conn: Connection, number: str):
    return conn.execute(text("SELECT * FROM silver.v_call_page WHERE call_number = :n"), {"n": number}).mappings().first()


def new_url() -> str:
    return f"https://example.test/nabory/{uuid.uuid4()}/"


class TestLanding:
    def test_a_page_lands_under_its_listed_url(self, conn: Connection) -> None:
        url = new_url()
        file_id = land_page(conn, url)

        row = conn.execute(text("SELECT * FROM silver.call_page WHERE url = :u"), {"u": url}).mappings().one()
        assert row["title"] == "Bony na cyfryzację"
        assert row["text"].startswith("Bony na cyfryzację\n\nNabór dla mikro")
        assert "Polityka cookies" not in row["text"]
        assert row["_file_id"] == file_id

    def test_a_changed_page_replaces_the_text(self, conn: Connection) -> None:
        url = new_url()
        land_page(conn, url)
        changed = PAGE.replace("200 000 zł".encode(), "300 000 zł".encode())
        land_page(conn, url, changed)

        texts = conn.execute(text("SELECT text FROM silver.call_page WHERE url = :u"), {"u": url}).scalars().all()
        assert len(texts) == 1 and "300 000 zł" in texts[0]


class TestJoin:
    def test_a_page_joins_its_call_by_url(self, conn: Connection) -> None:
        url = new_url()
        number = add_call(conn, url)
        land_page(conn, url)

        assert page_of(conn, number)["title"] == "Bony na cyfryzację"

    def test_the_page_is_the_listing_link_not_the_canonical_url(self, conn: Connection) -> None:
        # A cascade call: canonical_url is its EU portal page (never fetched), url the project's own call page
        link, canonical = new_url(), new_url()
        number = add_call(conn, link, canonical_url=canonical)
        land_page(conn, canonical)
        assert page_of(conn, number) is None

        land_page(conn, link)
        assert page_of(conn, number)["url"] == link
        targets = page_targets(conn)
        assert link in targets and canonical not in targets

    def test_calls_of_one_offer_share_its_page(self, conn: Connection) -> None:
        link, canonical = new_url(), new_url()
        first = add_call(conn, link, canonical_url=canonical)
        second = add_call(conn, link, canonical_url=canonical)
        land_page(conn, link)

        assert page_of(conn, first) is not None and page_of(conn, second) is not None

    def test_a_page_linked_by_several_offers_belongs_to_none(self, conn: Connection) -> None:
        schedule = new_url()
        first, second = add_call(conn, schedule), add_call(conn, schedule)
        land_page(conn, schedule)

        assert page_of(conn, first) is None and page_of(conn, second) is None
        assert schedule not in page_targets(conn)


class TestTargets:
    def test_open_and_undated_calls_are_targets_closed_ones_are_not(self, conn: Connection) -> None:
        undated, future, past = new_url(), new_url(), new_url()
        add_call(conn, undated)
        add_call(conn, future, closes_at="2999-01-01")
        add_call(conn, past, closes_at="2000-01-01")

        targets = page_targets(conn)
        assert undated in targets and future in targets
        assert past not in targets
        assert "not a url" not in targets

    def test_a_listing_value_that_is_not_a_url_is_never_a_target(self, conn: Connection) -> None:
        add_call(conn, "brak strony")
        assert "brak strony" not in page_targets(conn)


class FakeBlob:
    def __init__(self, store: dict[str, "FakeBlob"], name: str) -> None:
        self.store, self.name = store, name
        self.metadata: dict[str, str] | None = None
        self.body: bytes | None = None
        self.uploads = 0

    def upload_from_string(self, body: bytes, content_type: str) -> None:
        self.body, self.uploads = body, self.uploads + 1
        self.store[self.name] = self


class FakeBucket:
    def __init__(self) -> None:
        self.blobs: dict[str, FakeBlob] = {}

    def get_blob(self, name: str) -> FakeBlob | None:
        return self.blobs.get(name)

    def blob(self, name: str) -> FakeBlob:
        return self.blobs.get(name) or FakeBlob(self.blobs, name)


class FakeClient:
    def __init__(self) -> None:
        self.bucket_ = FakeBucket()

    def bucket(self, name: str) -> FakeBucket:
        return self.bucket_


class TestPublish:
    def test_the_list_is_published_once_and_rewritten_only_when_it_changes(self, conn: Connection) -> None:
        url = new_url()
        add_call(conn, url)
        client = FakeClient()

        first = publish_targets(conn, CALL_PAGES, client)
        again = publish_targets(conn, CALL_PAGES, client)
        add_call(conn, new_url())
        changed = publish_targets(conn, CALL_PAGES, client)

        blob = client.bucket_.blobs["control/call_page_targets.json"]
        assert (first["changed"], again["changed"], changed["changed"]) == (True, False, True)
        assert changed["urls"] == first["urls"] + 1
        assert blob.uploads == 2
        assert url in json.loads(blob.body)["urls"]


class TestDownstream:
    def test_the_page_text_feeds_the_extraction_and_changes_its_hash(self, conn: Connection) -> None:
        url = new_url()
        number = add_call(conn, url)
        query = text("SELECT input_text, text_hash FROM silver.v_extraction_input WHERE call_number = :n")
        before = conn.execute(query, {"n": number}).one()
        land_page(conn, url)
        after = conn.execute(query, {"n": number}).one()

        assert "Strona naboru:" not in before.input_text
        assert "Strona naboru:\nBony na cyfryzację" in after.input_text
        assert "Wkład własny co najmniej 15%." in after.input_text
        assert after.text_hash != before.text_hash

    def test_the_offer_mart_carries_the_page(self, conn: Connection) -> None:
        url = new_url()
        number = add_call(conn, url)
        land_page(conn, url)
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")

        row = conn.execute(
            text("SELECT o.* FROM gold.mart_offer o JOIN silver.call c USING (offer_id) WHERE c.call_number = :n"),
            {"n": number},
        ).mappings().one()
        assert row["page_url"] == url
        assert row["page_text"].startswith("Bony na cyfryzację")
        assert row["page_fetched_at"] is not None


@pytest.fixture
def forget_runs() -> Iterator[None]:
    """The refresh commits a run of its own; drop it afterwards."""
    with engine.connect() as conn:
        last = conn.execute(text("SELECT coalesce(max(id), 0) FROM ops.runs")).scalar_one()
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM ops.runs WHERE id > :id AND kind = 'refresh_marts'"), {"id": last})


@pytest.mark.usefixtures("forget_runs")
class TestRefreshHook:
    def test_the_refresh_reports_the_published_lists(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(handler, "publish_targets", lambda conn, target_list: {"urls": 3, "changed": False})
        result: dict[str, Any] = handler.refresh_marts()
        assert result["status"] == "SUCCESS"
        assert result["targets"] == {
            "call_page": {"urls": 3, "changed": False},
            "call_document": {"urls": 3, "changed": False},
        }

    def test_a_failed_publish_does_not_fail_the_refresh(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(conn: Connection, target_list: object) -> dict[str, object]:
            raise RuntimeError("bucket unreachable")

        monkeypatch.setattr(handler, "publish_targets", broken)
        result = handler.refresh_marts()
        assert result["status"] == "SUCCESS"
        assert "bucket unreachable" in result["targets"]["call_page"]["error"]
        assert "bucket unreachable" in result["targets"]["call_document"]["error"]
