"""Which records of a source describe the same listing (record linkage).

silver.call is keyed by call_number, which some contracts hash from a few columns. Two calls that agree on those columns
share the key and the later row replaces the earlier one. This module compares the records themselves, before they are
collapsed, and says what a shared key means:

  repeat     the same record again: only its place in the file differs;
  variant    another worksheet lists the same call with other wording: nothing that tells calls apart differs;
  collision  different calls under one key, so all but one are lost.

scripts/collision_report.py measures the keys as they are on a database. `match` is what replaces them: it gives every
record of a file the listing it continues, or says that it needs a new one. It is a pure function; nothing calls it on
load yet (step P0.3 of docs/plan-refaktor-silver.md).
"""

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# Where a record sits, not what it says. `lp` is the row's ordinal number in the regional tables.
POSITION_FIELDS = frozenset({"_sheet", "_row", "_layout", "lp"})
# Columns of silver.call that tell two calls apart
SIGNALS = ("call_code", "canonical_url", "title", "area", "opens_at", "closes_at", "budget_pln", "amount_min", "amount_max")

REPEAT, VARIANT, COLLISION = "repeat", "variant", "collision"


def record_fingerprint(record: Any) -> str:
    """Hash of what the record says, whatever its place in the file.

    Taken from the record in bronze, not from the built row: a column no contract maps ("Nabór 3" and "Nabór 4" of one
    grant scheme) may be the only difference between two calls.
    """
    content = record
    if isinstance(record, Mapping):
        content = {name: value for name, value in record.items() if name not in POSITION_FIELDS}
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class Observation:
    """One record of one file, as the current contract reads it."""

    file_id: int
    position: int
    key: str
    fingerprint: str
    sheet: str | None
    signals: tuple[str | None, ...]
    active: bool

    def differs_in(self, other: "Observation") -> list[str]:
        return [name for name, a, b in zip(SIGNALS, self.signals, other.signals, strict=True) if a != b]


def signals_of(row: Mapping[str, Any]) -> tuple[str | None, ...]:
    return tuple(None if row.get(name) is None else str(row[name]) for name in SIGNALS)


def relation(a: Observation, b: Observation) -> str:
    """What two observations of one file with the same key are to each other."""
    if a.fingerprint == b.fingerprint:
        return REPEAT
    # One table does not list a call twice, so two different rows of one worksheet are two calls
    if a.sheet != b.sheet and not a.differs_in(b):
        return VARIANT
    return COLLISION


def calls_in_file(observations: Iterable[Observation]) -> list[list[Observation]]:
    """Observations of one file and one key, grouped by the call they describe, in the file's order."""
    groups: list[list[Observation]] = []
    for observation in observations:
        same = [g for g in groups if any(member.fingerprint == observation.fingerprint for member in g)]
        # A variant has to fit the whole group, or a second worksheet would join two rows of the first one
        same = same or [g for g in groups if all(relation(member, observation) != COLLISION for member in g)]
        if same:
            same[0].append(observation)
        else:
            groups.append([observation])
    return groups


def by_key(observations: Iterable[Observation]) -> dict[str, list[Observation]]:
    keys: dict[str, list[Observation]] = defaultdict(list)
    for observation in observations:
        keys[observation.key].append(observation)
    return dict(keys)


# How a record found its listing, surest first (silver.call_observation.rule)
DECISION, RECORD, IDENTIFIER, LINK, ATTRIBUTES, NEW = "decision", "record", "identifier", "link", "attributes", "new"


@dataclass(frozen=True)
class Subject:
    """What a record says about which call it is."""

    observation: Observation
    # The source's own id of the call, when the contract names one (`identity.id`)
    identifier: str | None = None
    # Values that every record of one call shares (`identity.block`): only listings with the same ones are compared
    block: tuple[str | None, ...] = ()

    def signal(self, name: str) -> str | None:
        return self.observation.signals[SIGNALS.index(name)]


@dataclass(frozen=True)
class KnownListing:
    """A stored listing: its latest record, and the fingerprints of every record it ever had."""

    call_id: int
    latest: Subject
    fingerprints: frozenset[str] = frozenset()


@dataclass
class Match:
    """The records of one file that describe one call, and the listing they continue (None: a new one)."""

    subjects: list[Subject]
    call_id: int | None = None
    rule: str = NEW
    # Listings it could have continued, had there been one: the reason a person should look at it
    candidates: list[int] = field(default_factory=list)


def _agree(a: Subject, b: Subject, name: str) -> bool:
    return a.signal(name) is not None and a.signal(name) == b.signal(name)


def _contradict(a: Subject, b: Subject, name: str) -> bool:
    return None not in (a.signal(name), b.signal(name)) and a.signal(name) != b.signal(name)


def _money_contradicts(a: Subject, b: Subject) -> bool:
    return any(_contradict(a, b, name) for name in ("budget_pln", "amount_min", "amount_max"))


def _comparable(a: Subject, b: Subject) -> bool:
    """False when something certain says these are two calls (a cannot-link constraint)."""
    if a.identifier and b.identifier and a.identifier != b.identifier:
        return False
    return a.block == b.block and not _contradict(a, b, "call_code")


def _same_identifier(a: Subject, b: Subject) -> bool:
    return a.identifier is not None and a.identifier == b.identifier and not _contradict(a, b, "call_code")


def _same_link(a: Subject, b: Subject) -> bool:
    """One page. A page is reused for the next round, which has other dates and other money."""
    if not _comparable(a, b) or not _agree(a, b, "canonical_url"):
        return False
    return not (_contradict(a, b, "closes_at") and _money_contradicts(a, b))


def _same_attributes(a: Subject, b: Subject) -> bool:
    """The same dates and money under another name or link; or the same name and start with one correction."""
    if not _comparable(a, b):
        return False
    dates = _agree(a, b, "opens_at") and _agree(a, b, "closes_at")
    if dates and _agree(a, b, "budget_pln"):
        return True
    if a.signal("title") != b.signal("title") or a.signal("opens_at") != b.signal("opens_at"):
        return False
    corrections = (
        _contradict(a, b, "canonical_url"),
        _contradict(a, b, "closes_at"),
        _contradict(a, b, "area"),
        _money_contradicts(a, b),
    )
    return sum(corrections) <= 1


# Surest first. A rule decides only where one record and one listing point at each other and at nobody else
_RULES: tuple[tuple[str, Callable[[Subject, Subject], bool]], ...] = (
    (IDENTIFIER, _same_identifier),
    (LINK, _same_link),
    (ATTRIBUTES, _same_attributes),
)


def group_calls(subjects: Sequence[Subject]) -> list[Match]:
    """The records of one file, grouped by the call they describe (see calls_in_file)."""
    alike: dict[tuple, list[Subject]] = defaultdict(list)
    for subject in subjects:
        alike[(subject.identifier, subject.block, subject.observation.signals)].append(subject)
    matches = []
    for group in alike.values():
        by_observation = {id(subject.observation): subject for subject in group}
        for call in calls_in_file(subject.observation for subject in group):
            matches.append(Match([by_observation[id(observation)] for observation in call]))
    return sorted(matches, key=lambda match: match.subjects[0].observation.position)


def match(
    subjects: Sequence[Subject], known: Sequence[KnownListing], decisions: Mapping[str, int | None] | None = None
) -> list[Match]:
    """The listing each call of a file continues.

    `decisions` are those a person made: fingerprint -> the listing, or None for a listing of its own. Two calls of one
    file never share a listing. The result depends neither on the order of the records nor on that of the listings.
    When the evidence fits several listings, the call gets a new one and names them in `candidates`: two listings of one
    call can be joined later, two calls in one listing lose data.
    """
    decisions = decisions or {}
    matches = group_calls(subjects)
    free = {listing.call_id: listing for listing in known}
    waiting: list[Match] = []

    for found in matches:
        decided = next((s.observation.fingerprint for s in found.subjects if s.observation.fingerprint in decisions), None)
        if decided is None:
            waiting.append(found)
            continue
        found.call_id, found.rule = decisions[decided], DECISION
        if found.call_id is not None and free.pop(found.call_id, None) is None:
            raise ValueError(f"decision for {decided}: listing {found.call_id} is unknown or already taken in this file")

    def settle(rule: str, fits: Callable[[Match, KnownListing], bool], near: Callable[[Match], Iterable[int]]) -> None:
        nonlocal waiting
        options = {
            index: sorted({i for i in near(found) if i in free and fits(found, free[i])})
            for index, found in enumerate(waiting)
        }
        wanted: dict[int, int] = defaultdict(int)
        for ids in options.values():
            for call_id in ids:
                wanted[call_id] += 1
        left = []
        for index, found in enumerate(waiting):
            ids = options[index]
            if len(ids) == 1 and wanted[ids[0]] == 1:
                found.call_id, found.rule = ids[0], rule
                del free[ids[0]]
            else:
                found.candidates = sorted({*found.candidates, *ids})
                left.append(found)
        waiting = left

    by_fingerprint: dict[str, list[int]] = defaultdict(list)
    by_identifier: dict[str | None, list[int]] = defaultdict(list)
    by_block: dict[tuple, list[int]] = defaultdict(list)
    for listing in known:
        for fingerprint in {*listing.fingerprints, listing.latest.observation.fingerprint}:
            by_fingerprint[fingerprint].append(listing.call_id)
        by_identifier[listing.latest.identifier].append(listing.call_id)
        by_block[listing.latest.block].append(listing.call_id)

    settle(
        RECORD,
        lambda found, listing: True,
        lambda found: [i for s in found.subjects for i in by_fingerprint.get(s.observation.fingerprint, ())],
    )
    for rule, fits in _RULES:
        settle(
            rule,
            lambda found, listing, fits=fits: any(fits(subject, listing.latest) for subject in found.subjects),
            lambda found, rule=rule: (
                by_identifier.get(found.subjects[0].identifier, ())
                if rule == IDENTIFIER
                else by_block.get(found.subjects[0].block, ())
            ),
        )
    for found in matches:
        # Taken by a surer match of another call since: no longer a candidate
        found.candidates = [] if found.call_id is not None else [i for i in found.candidates if i in free]
    return matches
