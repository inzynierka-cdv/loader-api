"""Which records of a source describe the same listing (record linkage).

silver.call is keyed by call_number, which some contracts hash from a few columns. Two calls that agree on those columns
share the key and the later row replaces the earlier one. This module compares the records themselves, before they are
collapsed, and says what a shared key means:

  repeat     the same record again: only its place in the file differs;
  variant    another worksheet lists the same call with other wording: nothing that tells calls apart differs;
  collision  different calls under one key, so all but one are lost.

It only describes the keys as they are. scripts/collision_report.py measures them on a database.
"""

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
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
        for group in groups:
            if any(relation(member, observation) != COLLISION for member in group):
                group.append(observation)
                break
        else:
            groups.append([observation])
    return groups


def by_key(observations: Iterable[Observation]) -> dict[str, list[Observation]]:
    keys: dict[str, list[Observation]] = defaultdict(list)
    for observation in observations:
        keys[observation.key].append(observation)
    return dict(keys)
