"""Which listing each record continues, on the saved files and in memory (no database)."""

import random
from collections import Counter
from typing import Any

import pytest
from conftest import file_meta, fixture_bytes

from app.core.call_identity import (
    ATTRIBUTES,
    DECISION,
    IDENTIFIER,
    LINK,
    NEW,
    RECORD,
    KnownListing,
    Match,
    Observation,
    Subject,
    match,
    record_fingerprint,
    signals_of,
)
from app.core.contracts import TableSpec, _check_spec
from app.core.parsers import parse_records
from app.core.processing import TableRows, build_every_row, subject_of
from app.core.registry import CONTRACTS


def records_of(source: str, fixture: str) -> list[dict]:
    return parse_records(CONTRACTS[source], fixture_bytes(fixture))


class Store:
    """The listings of one source, as the tables of migration 027 will keep them."""

    def __init__(self, source: str) -> None:
        self.spec = CONTRACTS[source].core[0]
        self.listings: dict[int, KnownListing] = {}
        self.decisions: dict[str, int | None] = {}

    def load(self, records: list[dict]) -> list[Match]:
        subjects = []
        for entry in build_every_row(self.spec, {"file": file_meta(), "records": records}, 1, TableRows()):
            observation = Observation(
                1, entry.position, entry.row["call_number"], record_fingerprint(entry.item), entry.item.get("_sheet"),
                signals_of(entry.row), True,
            )
            subjects.append(subject_of(self.spec, entry, observation))
        matches = match(subjects, list(self.listings.values()), self.decisions)
        for found in matches:
            call_id = found.call_id or max(self.listings, default=0) + 1
            before = self.listings[call_id].fingerprints if call_id in self.listings else frozenset()
            fingerprints = before | {subject.observation.fingerprint for subject in found.subjects}
            self.listings[call_id] = KnownListing(call_id, found.subjects[-1], fingerprints)
            found.call_id = call_id
        return matches

    def ids(self, matches: list[Match], **said: Any) -> dict[str | None, int]:
        """Link or title -> listing, for the calls whose title holds the text."""
        return {
            found.subjects[0].signal(said["by"]): found.call_id
            for found in matches
            if said["title"] in (found.subjects[0].signal("title") or "")
        }


FILES = [
    # source, fixture, accepted records, calls
    ("xlsx", "xlsx_regionalne.xlsx", 130, 130),
    ("xlsx", "xlsx_krajowe.xlsx", 71, 54),
    ("feng", "feng_harmonogram.xlsx", 26, 26),
    ("feng", "feng_paih.xlsx", 13, 13),
    ("sedia", "sedia_search.json", 12, 12),
    ("portal", "portal_calls.html", 10, 10),
    ("govpl", "govpl_nfosigw.html", 38, 38),
    ("govpl", "govpl_mrirw.html", 24, 24),
]


@pytest.mark.parametrize(("source", "fixture", "accepted", "calls"), FILES)
def test_a_file_gives_every_call_a_listing_and_the_same_one_next_time(source, fixture, accepted, calls) -> None:
    store, records = Store(source), records_of(source, fixture)
    first = store.load(records)
    assert sum(len(found.subjects) for found in first) == accepted
    assert len(first) == len(store.listings) == calls
    assert {found.rule for found in first} == {NEW}

    shuffled = list(records)
    random.Random(7).shuffle(shuffled)
    again = store.load(shuffled)
    assert Counter(found.rule for found in again) == {RECORD: calls}
    assert len(store.listings) == calls
    listing = {s.observation.fingerprint: found.call_id for found in first for s in found.subjects}
    assert all(found.call_id == listing[s.observation.fingerprint] for found in again for s in found.subjects)


def narew(**changes: Any) -> dict[str, Any]:
    return {
        "_sheet": "Podlaskie", "_row": 11, "_layout": "regional", "program": "Regional programmes",
        "region": "Podlaskie", "lp": 10, "measure_number": "5.4", "name": "Lokalna kultura i turystyka",
        "institution": "Stowarzyszenie N.A.R.E.W.", "date_from": "2026-10-01T00:00:00",
        "date_to": "2026-10-16T00:00:00", "budget": 0.52, "for_enterprises": "NIE",
        "link": "https://stowarzyszenienarew.org.pl/260/nabor-nr-152026efrr.html",
    } | changes


SIBLING = {"_row": 12, "budget": 3.66, "link": "https://stowarzyszenienarew.org.pl/261/nabor-nr-162026efrr.html"}


def only(matches: list[Match]) -> Match:
    (found,) = matches
    return found


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"_row": 40, "lp": 39}, RECORD),
        ({"budget": 0.6}, LINK),
        ({"date_to": "2026-11-16T00:00:00"}, LINK),
        ({"name": "Lokalna kultura (EFRR)", "link": "https://stowarzyszenienarew.org.pl/300/nabor.html"}, ATTRIBUTES),
        ({"link": "https://stowarzyszenienarew.org.pl/300/nabor.html"}, ATTRIBUTES),
    ],
)
def test_a_changed_record_continues_its_listing(changes: dict[str, Any], rule: str) -> None:
    store = Store("xlsx")
    before = only(store.load([narew()]))
    after = only(store.load([narew(**changes)]))
    assert (after.call_id, after.rule) == (before.call_id, rule)


@pytest.mark.parametrize(
    "changes",
    [
        SIBLING,
        # The next round on the same page
        {"date_from": "2027-10-01T00:00:00", "date_to": "2027-10-16T00:00:00", "budget": 0.9},
        {"institution": "LGD Brama na Podlasie"},
        {"region": "Lubelskie", "_sheet": "Lubelskie"},
    ],
)
def test_another_call_does_not_take_over_a_listing(changes: dict[str, Any]) -> None:
    store = Store("xlsx")
    before = only(store.load([narew()]))
    after = only(store.load([narew(**changes)]))
    assert after.call_id != before.call_id
    assert after.rule == NEW and after.candidates == []


def test_two_official_numbers_are_two_calls() -> None:
    store = Store("xlsx")
    first = only(store.load([narew(name="Nabór FEPD.05.04-IZ.00-001/26")]))
    second = only(store.load([narew(name="Nabór FEPD.05.04-IZ.00-002/26")]))
    assert first.call_id != second.call_id
    renamed = only(store.load([narew(name="Nowa nazwa FEPD.05.04-IZ.00-002/26", budget=9, date_to=None)]))
    assert (renamed.call_id, renamed.rule) == (second.call_id, IDENTIFIER)


def test_a_record_that_fits_two_listings_gets_its_own_and_names_them() -> None:
    store = Store("xlsx")
    pair = [narew(link=None), narew(link=None, _row=12, budget=3.66)]
    known = [found.call_id for found in store.load(pair)]

    unclear = only(store.load([narew(link=None, budget=5.0)]))

    assert unclear.rule == NEW and unclear.call_id not in known
    assert unclear.candidates == known


def test_a_decision_outranks_the_rules_and_holds_on_the_next_run() -> None:
    store = Store("xlsx")
    first, _ = store.load([narew(link=None), narew(link=None, _row=12, budget=3.66)])
    unclear = narew(link=None, budget=5.0)
    store.decisions[record_fingerprint(unclear)] = first.call_id
    for _ in range(2):
        found = only(store.load([unclear]))
        assert (found.call_id, found.rule) == (first.call_id, DECISION)

    apart = Store("xlsx")
    before = only(apart.load([narew()]))
    changed = narew(budget=0.6)
    apart.decisions[record_fingerprint(changed)] = None
    assert only(apart.load([changed])).call_id != before.call_id


def test_a_record_that_changes_back_returns_to_its_listing() -> None:
    store = Store("xlsx")
    ids = {only(store.load([narew(budget=budget)])).call_id for budget in (0.52, 0.6, 0.52)}
    assert len(ids) == 1


def test_rounds_told_apart_by_an_unmapped_column_follow_their_own_changes() -> None:
    records = [r for r in records_of("feng", "feng_paih.xlsx") if "Innostart" in str(r["title"])]
    assert len(records) == 3
    store = Store("feng")
    before = [found.call_id for found in store.load(records)]
    # Nabór 3 gets its remark reworded; nabór 4 is still the same record, so only one listing is left for it
    changed = [r | {"info": "Nabór 3 - luty 2027"} if "Nabór 3" in str(r["info"]) else r for r in records]
    after = store.load(changed)
    assert [found.call_id for found in after] == before
    assert Counter(found.rule for found in after) == {RECORD: 2, ATTRIBUTES: 1}


def test_cascade_calls_of_one_topic_never_replace_each_other() -> None:
    calls = [r for r in records_of("sedia", "sedia_search.json") if r["metadata"]["identifier"] == ["I3-2024-INV2a"]]
    store = Store("sedia")
    first, second = (only(store.load([record])) for record in calls)
    assert first.call_id != second.call_id
    changed = calls[0] | {"summary": "Changed", "checksum": "0"}
    assert only(store.load([changed])).rule == IDENTIFIER


def test_a_second_worksheet_does_not_join_two_rows_of_the_first() -> None:
    def subject(position: int, sheet: str, fingerprint: str) -> Subject:
        return Subject(Observation(1, position, "k", fingerprint, sheet, signals_of({"title": "Innostart"}), True))

    found = match([subject(1, "A", "a1"), subject(2, "B", "b1"), subject(3, "A", "a2")], [])
    assert [[s.observation.fingerprint for s in call.subjects] for call in found] == [["a1", "b1"], ["a2"]]


def test_a_decision_for_an_unknown_listing_is_an_error() -> None:
    store = Store("xlsx")
    store.decisions[record_fingerprint(narew())] = 99
    with pytest.raises(ValueError, match="listing 99"):
        store.load([narew()])


@pytest.mark.parametrize("source", ["feng", "govpl", "parp_calls", "portal", "sedia", "xlsx"])
def test_every_source_of_calls_says_how_to_tell_them_apart(source: str) -> None:
    assert CONTRACTS[source].core[0].identity is not None


@pytest.mark.parametrize(
    ("identity", "message"),
    [
        ({}, "needs an id or a block"),
        ({"id": "missing"}, "identity missing is not a stored column"),
        ({"block": ["tmp"]}, "identity tmp is not a stored column"),
        ({"block": ["@.name"]}, "takes columns, not paths"),
    ],
)
def test_a_wrong_identity_stops_the_contract(identity: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _check_spec(TableSpec.model_validate({
            "table": "silver.demo", "from": "$.records[*]", "map": {"name": "@.name", "tmp": "@.tmp"},
            "key": ["name"], "load_mode": "insert_if_new", "scratch": ["tmp"], "identity": identity,
        }))
