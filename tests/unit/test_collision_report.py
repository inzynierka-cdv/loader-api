"""What the collision report says about the saved files (no database)."""

from datetime import UTC, date, datetime

import pytest
from conftest import file_meta, fixture_bytes

from app.core.call_identity import record_fingerprint
from app.core.parsers import parse_records
from app.core.registry import CONTRACTS
from scripts.collision_report import Listing, RecordReader, SourceReport, cautious_link_edges, markdown

NOW = datetime(2026, 9, 1, tzinfo=UTC)


def report(source: str, *files: list[dict]) -> dict:
    reader, result = RecordReader(CONTRACTS[source], NOW), SourceReport()
    for number, records in enumerate(files, start=1):
        result.add(*reader.read(number, file_meta(number), records))
    return result.as_dict()


def records_of(source: str, fixture: str) -> list[dict]:
    return parse_records(CONTRACTS[source], fixture_bytes(fixture))


@pytest.mark.parametrize(
    ("source", "fixture", "keys", "repeats", "variants", "collisions", "lost"),
    [
        ("xlsx", "xlsx_regionalne.xlsx", 124, 0, 0, 6, 6),
        ("xlsx", "xlsx_krajowe.xlsx", 52, 16, 1, 2, 2),
        ("feng", "feng_paih.xlsx", 12, 0, 0, 1, 1),
        ("feng", "feng_harmonogram.xlsx", 26, 0, 0, 0, 0),
        # Two cascade calls of one parent topic: metadata.identifier names the topic, not the call
        ("sedia", "sedia_search.json", 11, 0, 0, 1, 1),
        ("portal", "portal_calls.html", 10, 0, 0, 0, 0),
        ("govpl", "govpl_nfosigw.html", 38, 0, 0, 0, 0),
    ],
)
def test_the_calls_each_file_loses(source, fixture, keys, repeats, variants, collisions, lost) -> None:
    found = report(source, records_of(source, fixture))
    assert (found["keys"], found["repeats"], found["variants"]) == (keys, repeats, variants)
    assert (found["collisions"], found["lost"]) == (collisions, lost)


def test_the_two_narew_calls_are_named_with_their_budgets() -> None:
    found = report("xlsx", records_of("xlsx", "xlsx_regionalne.xlsx"))
    collision = found["examples"]["collisions"]["xlsx:2c01227f5c13a384"]
    assert {float(row["budget_pln"]) for row in collision["rows"]} == {520_000, 3_660_000}
    assert {"budget_pln", "canonical_url"} <= set(collision["differs_in"])


def test_the_same_file_again_changes_nothing() -> None:
    records = records_of("xlsx", "xlsx_regionalne.xlsx")
    once, twice = report("xlsx", records), report("xlsx", records, list(reversed(records)))
    assert twice["changed"] == 0
    assert (twice["keys"], twice["collisions"], twice["lost"]) == (once["keys"], once["collisions"], once["lost"])


def test_a_new_budget_is_an_update_and_a_new_deadline_with_a_new_link_is_suspect() -> None:
    record = {
        "_sheet": "Lubelskie", "_row": 2, "_layout": "regional", "region": "Lubelskie", "program": "Regional programmes",
        "measure_number": "1.1", "name": "Nabór", "institution": "LAWP", "date_from": "2026-10-01T00:00:00",
        "date_to": "2026-10-30T00:00:00", "budget": 1.0, "link": "https://example.test/a",
    }
    updated = report("xlsx", [record], [record | {"budget": 2.0}])
    assert (updated["changed"], updated["suspect"]) == (1, 0)
    replaced = report("xlsx", [record], [record | {"link": "https://example.test/b", "date_to": "2026-12-30T00:00:00"}])
    assert (replaced["changed"], replaced["suspect"], replaced["active_suspect"]) == (1, 1, 1)


def test_a_fingerprint_ignores_the_place_and_sees_unmapped_columns() -> None:
    record = {"_sheet": "A", "_row": 1, "lp": 1, "name": "Innostart", "info": "Nabór 3"}
    assert record_fingerprint(record) == record_fingerprint(record | {"_sheet": "B", "_row": 9, "lp": 7})
    assert record_fingerprint(record) != record_fingerprint(record | {"info": "Nabór 4"})


def test_a_link_joins_only_single_candidates_of_two_sources() -> None:
    def listing(number: str, source: str, link: str, code: str | None = None, closes: date | None = None) -> Listing:
        return Listing(number, source, code, link, closes, False)

    edges = cautious_link_edges([
        listing("a", "portal", "one"), listing("b", "xlsx", "one"),
        # A schedule page shared by two rows of one source
        listing("c", "govpl", "shared"), listing("d", "govpl", "shared"), listing("e", "portal", "shared"),
        listing("f", "portal", "codes", code="X.01"), listing("g", "xlsx", "codes", code="X.02"),
        listing("h", "portal", "dates", closes=date(2026, 1, 1)),
        listing("i", "xlsx", "dates", closes=date(2026, 2, 1)),
    ])
    assert edges == [(2, "a", "b")]


def test_the_markdown_lists_examples() -> None:
    links = {"offers_now": 1, "examples": {"offers_split": [], "pages_lost": []}}
    text = markdown({
        "measured_at": NOW.isoformat(),
        "sources": {"feng": report("feng", records_of("feng", "feng_paih.xlsx"))},
        "links": links,
        "state": {"files": []},
    })
    assert "columns no contract maps" in text
