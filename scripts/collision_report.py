"""How many calls the keys of silver.call lose, measured from bronze (step P0.1 of docs/plan-refaktor-silver.md).

    python -m scripts.collision_report                          # Markdown on stdout
    python -m scripts.collision_report --json report.json       # and everything, with every example, as JSON
    python -m scripts.collision_report --source xlsx --source feng

silver.call cannot show the rows it lost, so the report rebuilds the rows of each loaded file from its latest batch in
bronze, with the current contracts, and looks at them before rows with one key are collapsed. It reads one snapshot of
the database in a READ ONLY transaction, never touches the bucket and calls no model.

Counts are given for the whole history and for active calls (no deadline, or a deadline still ahead):

  repeats          the same record again in one file, harmless
  variants         one call listed by two worksheets in other words, harmless
  collisions       keys that one file gives to different calls; `lost` is how many of those calls silver cannot hold
  changed          keys whose record changed between files: an update, or another call under the same key
    suspect        those where the call number, or both the deadline and the link, changed: look at them by hand
  split numbers    official call numbers found under several keys of one source: one call, several listings
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from app.core.call_identity import (
    REPEAT,
    SIGNALS,
    VARIANT,
    Observation,
    by_key,
    calls_in_file,
    record_fingerprint,
    relation,
    signals_of,
)
from app.core.contracts import Contract, TableSpec
from app.core.offer_resolution import components
from app.core.processing import TableRows, build_every_row
from app.core.registry import CONTRACTS
from app.db.session import engine
from app.handlers.new_file import file_meta
from scripts.replay import latest_batch, loaded_files

CALL_TABLE = "silver.call"
EXAMPLES = 10
# Deadlines this far apart still describe one call (as in silver.v_call_match)
DEADLINE_TOLERANCE_DAYS = 3


def call_spec(contract: Contract) -> TableSpec | None:
    return next((spec for spec in contract.core if spec.table == CALL_TABLE), None)


class RecordReader:
    """Observations of a file's records. A schedule repeats most rows every day, so each record is built once."""

    def __init__(self, contract: Contract, now: datetime) -> None:
        self.contract = contract
        spec = call_spec(contract)
        assert spec is not None
        self.spec = spec
        self.now = now
        # Everything but the row number: a contract may map any other field. None: the contract rejects the record
        self._built: dict[str, tuple[str, tuple[str | None, ...], bool] | None] = {}

    def read(self, file_id: int, meta: dict[str, Any], records: list[Any]) -> tuple[list[Observation], int]:
        """The file's accepted records, and how many the contract rejects."""
        cache_keys = [_cache_key(record) for record in records]
        fresh = {key: record for key, record in zip(cache_keys, records, strict=True) if key not in self._built}
        if fresh:
            self._build(list(fresh), list(fresh.values()), file_id, meta)
        observations, rejected = [], 0
        for position, (cache_key, record) in enumerate(zip(cache_keys, records, strict=True), start=1):
            built = self._built[cache_key]
            if built is None:
                rejected += 1
                continue
            key, signals, active = built
            sheet = record.get("_sheet") if isinstance(record, dict) else None
            observations.append(
                Observation(file_id, position, key, record_fingerprint(record), sheet, signals, active)
            )
        return observations, rejected

    def _build(self, cache_keys: list[str], records: list[Any], file_id: int, meta: dict[str, Any]) -> None:
        self._built.update(dict.fromkeys(cache_keys))
        documents = records if self.contract.is_manifest else [{"file": meta, "records": records}]
        for number, document in enumerate(documents):
            for entry in build_every_row(self.spec, document, file_id, TableRows()):
                cache_key = cache_keys[number if self.contract.is_manifest else entry.position - 1]
                closes_at = entry.row.get("closes_at")
                self._built[cache_key] = (
                    str(entry.row["call_number"]),
                    signals_of(entry.row),
                    closes_at is None or _moment(closes_at) >= self.now,
                )


def _cache_key(record: Any) -> str:
    content = {k: v for k, v in record.items() if k != "_row"} if isinstance(record, dict) else record
    return json.dumps(content, sort_keys=True, ensure_ascii=False, default=str)


def _moment(value: Any) -> datetime:
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    if isinstance(moment, date) and not isinstance(moment, datetime):
        moment = datetime(moment.year, moment.month, moment.day)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


@dataclass
class SourceReport:
    """Running totals of one source; add its files in the order they landed."""

    files: int = 0
    files_without_bronze: list[int] = field(default_factory=list)
    records: int = 0
    rejected: int = 0
    repeats: int = 0
    variants: int = 0
    # Key -> the most different calls one file gave it, and whether any of them is active in the file seen last
    collisions: dict[str, dict[str, Any]] = field(default_factory=dict)
    changed: dict[str, dict[str, Any]] = field(default_factory=dict)
    _last: dict[str, Observation] = field(default_factory=dict)
    _keys_of_code: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def add(self, observations: list[Observation], rejected: int = 0) -> None:
        self.files += 1
        self.records += len(observations) + rejected
        self.rejected += rejected
        for key, group in by_key(observations).items():
            calls = calls_in_file(group)
            for call in calls:
                kinds = Counter(relation(call[0], other) for other in call[1:])
                self.repeats += kinds[REPEAT]
                self.variants += kinds[VARIANT]
            if len(calls) > 1:
                self._collision(key, [call[0] for call in calls])
            for observation in group:
                if observation.signals[0]:
                    self._keys_of_code[observation.signals[0]].add(key)
            # A colliding key has no single record to compare with the next file
            if len(calls) == 1:
                self._change(key, calls[0][-1])
            self._last[key] = group[-1]

    def _collision(self, key: str, calls: list[Observation]) -> None:
        known = self.collisions.get(key)
        entry = {
            "calls": max(len(calls), known["calls"] if known else 0),
            "active": sum(call.active for call in calls),
            "file_id": calls[0].file_id,
            "differs_in": sorted({name for call in calls[1:] for name in calls[0].differs_in(call)}),
            "rows": [_describe(call) for call in calls],
        }
        self.collisions[key] = entry

    def _change(self, key: str, current: Observation) -> None:
        previous = self._last.get(key)
        if previous is None or previous.fingerprint == current.fingerprint or key in self.collisions:
            return
        fields = previous.differs_in(current)
        code, link = SIGNALS.index("call_code"), SIGNALS.index("canonical_url")
        numbers = {previous.signals[code], current.signals[code]} - {None}
        links = {previous.signals[link], current.signals[link]} - {None}
        suspect = len(numbers) > 1 or (len(links) > 1 and "closes_at" in fields)
        known = self.changed.get(key)
        if known and known["suspect"] and not suspect:
            return
        self.changed[key] = {
            "suspect": suspect,
            "active": current.active,
            "differs_in": fields,
            "rows": [_describe(previous), _describe(current)],
        }

    def as_dict(self) -> dict[str, Any]:
        split = {code: sorted(keys) for code, keys in self._keys_of_code.items() if len(keys) > 1}
        suspects = {key: entry for key, entry in self.changed.items() if entry["suspect"]}
        return {
            "files": self.files,
            "files_without_bronze": self.files_without_bronze,
            "records": self.records,
            "rejected": self.rejected,
            "keys": len(self._last),
            "active_keys": sum(observation.active for observation in self._last.values()),
            "repeats": self.repeats,
            "variants": self.variants,
            "collisions": len(self.collisions),
            "lost": sum(entry["calls"] - 1 for entry in self.collisions.values()),
            "active_collisions": sum(entry["active"] > 0 for entry in self.collisions.values()),
            "active_lost": sum(max(entry["active"] - 1, 0) for entry in self.collisions.values()),
            "changed": len(self.changed),
            "suspect": len(suspects),
            "active_suspect": sum(entry["active"] for entry in suspects.values()),
            "split_numbers": len(split),
            "examples": {"collisions": self.collisions, "suspect": suspects, "split_numbers": split},
        }


def _describe(observation: Observation) -> dict[str, Any]:
    said = {name: value for name, value in zip(SIGNALS, observation.signals, strict=True) if value is not None}
    return {"file_id": observation.file_id, "record": observation.position, "sheet": observation.sheet, **said}


def measure_source(conn: Connection, contract: Contract, now: datetime) -> dict[str, Any]:
    reader, report = RecordReader(contract, now), SourceReport()
    for file in loaded_files(conn, contract.source):
        records = latest_batch(conn, contract, file["id"])
        if not records:
            report.files_without_bronze.append(file["id"])
            continue
        meta = file_meta(
            file["bucket"], file["path"], file["generation"], file["id"], file["object_metadata"] or {},
            file["landed_at"], file["sha256"],
        )
        report.add(*reader.read(file["id"], meta, records))
    return report.as_dict()


@dataclass(frozen=True)
class Listing:
    number: str
    source: str
    code: str | None
    link: str | None
    closes_on: date | None
    approximate: bool


def cautious_link_edges(listings: Iterable[Listing]) -> list[tuple[int, str, str]]:
    """The same link as a signal: only between sources, with one candidate in each, and nothing against it."""
    by_link: dict[str, dict[str, list[Listing]]] = defaultdict(lambda: defaultdict(list))
    for listing in listings:
        if listing.link:
            by_link[listing.link][listing.source].append(listing)
    edges = []
    for sources in by_link.values():
        single = sorted((group[0] for group in sources.values() if len(group) == 1), key=lambda item: item.number)
        for i, a in enumerate(single):
            edges.extend((2, a.number, b.number) for b in single[i + 1 :] if _compatible(a, b))
    return edges


def _compatible(a: Listing, b: Listing) -> bool:
    if a.code and b.code and a.code != b.code:
        return False
    if a.closes_on and b.closes_on and not a.approximate and not b.approximate:
        return abs((a.closes_on - b.closes_on).days) <= DEADLINE_TOLERANCE_DAYS
    return True


def measure_links(conn: Connection) -> dict[str, Any]:
    """Offers that only a shared link holds together, and what a cautious use of links would do to them."""
    rows = conn.execute(
        text(
            "SELECT call_number, source, call_code, canonical_url, url, offer_id, "
            "(closes_at AT TIME ZONE 'Europe/Warsaw')::date AS closes_on, "
            "COALESCE(approximate_deadline, false) AS approximate, "
            "closes_at IS NULL OR closes_at >= now() AS active FROM silver.call"
        )
    ).all()
    edges = [tuple(row) for row in conn.execute(text("SELECT strength, a, b FROM silver.v_offer_edge"))]
    codes = {row.call_number: row.call_code for row in rows}
    listings = [
        Listing(row.call_number, row.source, row.call_code, row.canonical_url, row.closes_on, row.approximate)
        for row in rows
    ]
    others = [edge for edge in edges if edge[0] != 2]
    now = components(codes, edges)
    without = components(codes, others)
    cautious = components(codes, [*others, *cautious_link_edges(listings)])

    group_now, group_then = _index(now), _index(cautious)
    details = {row.call_number: row for row in rows}
    split = []
    for group in now:
        parts = {group_then[number] for number in group}
        if len(parts) > 1:
            split.append({
                "offer_ids": sorted({details[n].offer_id for n in group if details[n].offer_id is not None}),
                "active": any(details[n].active for n in group),
                "parts": len(parts),
                "listings": group,
            })
    # A page counts as a call's own only while one offer links to it: splitting an offer takes its page away
    owners_now: dict[str, set[int]] = defaultdict(set)
    owners_then: dict[str, set[int]] = defaultdict(set)
    for row in rows:
        owners_now[row.url].add(group_now[row.call_number])
        owners_then[row.url].add(group_then[row.call_number])
    pages = set(conn.execute(text("SELECT url FROM silver.call_page")).scalars())
    lost_pages = sorted(url for url in pages if len(owners_now[url]) == 1 and len(owners_then[url]) > 1)
    return {
        "offers_now": len(now),
        "offers_without_links": len(without),
        "offers_with_cautious_links": len(cautious),
        "offers_split": len(split),
        "active_offers_split": sum(item["active"] for item in split),
        "pages_lost": len(lost_pages),
        "examples": {"offers_split": split, "pages_lost": lost_pages},
    }


def _index(groups: list[list[str]]) -> dict[str, int]:
    return {number: index for index, group in enumerate(groups) for number in group}


_STATE = {
    "files": "SELECT source, status, count(*) AS files FROM ops.files GROUP BY 1, 2 ORDER BY 1, 2",
    "listings": (
        "SELECT source, count(*) AS listings, count(DISTINCT offer_id) AS offers, "
        "count(*) FILTER (WHERE offer_id IS NULL) AS unassigned, "
        "count(*) FILTER (WHERE closes_at IS NULL OR closes_at >= now()) AS active "
        "FROM silver.call GROUP BY 1 ORDER BY 1"
    ),
    "extractions": (
        "SELECT model, prompt_version, status, count(*) AS results, count(DISTINCT call_number) AS listings, "
        "count(DISTINCT text_hash) AS input_keys FROM silver.call_extraction GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
    ),
    "diagnostics": (
        "SELECT 'missing documents' AS diagnostic, count(*) AS rows FROM ops.v_missing_call_documents "
        "UNION ALL SELECT 'unmatched corrections', count(*) FROM ops.v_unmatched_corrections "
        "UNION ALL SELECT 'fact conflicts', count(*) FROM ops.v_fact_conflicts "
        "UNION ALL SELECT 'parser drift', count(*) FROM ops.v_parser_drift"
    ),
    "tables": (
        "SELECT 'offer aliases' AS item, count(*) AS rows FROM silver.offer_alias "
        "UNION ALL SELECT 'pages', count(*) FROM silver.call_page "
        "UNION ALL SELECT 'documents', count(*) FROM silver.call_document "
        "UNION ALL SELECT 'document versions', count(*) FROM silver.document_version "
        "UNION ALL SELECT 'criteria', count(*) FROM silver.criterion "
        "UNION ALL SELECT 'listing changes', count(*) FROM silver.call_change "
        "UNION ALL SELECT 'active corrections', count(*) FROM silver.fact_override WHERE is_active"
    ),
    # What a new key has to reach: columns named call_number, and functions whose body mentions it
    "dependencies": (
        "SELECT CASE c.relkind WHEN 'r' THEN 'table' WHEN 'v' THEN 'view' ELSE 'materialized view' END AS kind, "
        "n.nspname || '.' || c.relname AS name, "
        "EXISTS (SELECT 1 FROM pg_constraint f WHERE f.conrelid = c.oid AND f.contype = 'f' "
        "AND f.confrelid = 'silver.call'::regclass) AS references_call "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'call_number' AND NOT a.attisdropped "
        "WHERE n.nspname IN ('silver', 'gold', 'ops') AND c.relkind IN ('r', 'v', 'm') "
        "UNION ALL SELECT 'function', n.nspname || '.' || p.proname, false "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname IN ('silver', 'ops') AND p.prosrc LIKE '%call_number%' ORDER BY 1, 2"
    ),
}


def measure(conn: Connection, sources: list[str]) -> dict[str, Any]:
    now = conn.execute(text("SELECT now()")).scalar_one()
    return {
        "measured_at": now.isoformat(),
        "contracts": {name: CONTRACTS[name].sha256 for name in sources},
        "sources": {name: measure_source(conn, CONTRACTS[name], now) for name in sources},
        "links": measure_links(conn),
        "state": {
            name: [dict(row) for row in conn.execute(text(sql)).mappings()] for name, sql in _STATE.items()
        },
    }


def _table(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return ["(none)", ""]
    names = list(rows[0])
    lines = ["| " + " | ".join(names) + " |", "|" + "---|" * len(names)]
    lines += ["| " + " | ".join(_cell(row[name]) for name in names) + " |" for row in rows]
    return [*lines, ""]


def _cell(value: Any) -> str:
    return " ".join(str(value).split()).replace("|", "\\|")


def markdown(report: dict[str, Any]) -> str:
    counts = (
        "files", "records", "rejected", "keys", "active_keys", "repeats", "variants", "collisions", "lost",
        "active_collisions", "active_lost", "changed", "suspect", "active_suspect", "split_numbers",
    )
    lines = ["# Keys of silver.call", "", f"Measured at {report['measured_at']}.", "", "## Per source", ""]
    lines += _table([
        {"source": name, **{count: source[count] for count in counts}, "no bronze": len(source["files_without_bronze"])}
        for name, source in report["sources"].items()
    ])
    for name, source in report["sources"].items():
        for kind, title in (("collisions", "different calls in one file"), ("suspect", "suspect changes between files")):
            found = source["examples"][kind]
            if not found:
                continue
            lines += [f"### {name}: {title} ({min(len(found), EXAMPLES)} of {len(found)})", ""]
            for key, entry in list(found.items())[:EXAMPLES]:
                lines.append(f"- `{key}`, differs in: {', '.join(entry['differs_in']) or 'columns no contract maps'}")
                for row in entry["rows"]:
                    shown = ("title", "budget_pln", "closes_at", "call_code", "canonical_url")
                    said = "; ".join(_cell(row[column]) for column in shown if column in row)
                    lines.append(f"  - file {row['file_id']}, record {row['record']}: {said}")
            lines.append("")
    links = report["links"]
    lines += ["## Offers held together by a shared link", ""]
    lines += _table([{name: value for name, value in links.items() if name != "examples"}])
    for item in links["examples"]["offers_split"][:EXAMPLES]:
        lines.append(f"- offer {item['offer_ids']} into {item['parts']}: {', '.join(item['listings'][:6])}")
    lines.append("")
    for name, rows in report["state"].items():
        lines += [f"## {name.capitalize()}", "", *_table(rows)]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", action="append", default=[], help="only this source of calls; repeat for several")
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write the whole report, every example included")
    args = parser.parse_args(argv)
    known = [name for name, contract in CONTRACTS.items() if call_spec(contract)]
    unknown = [name for name in args.source if name not in known]
    if unknown:
        parser.error(f"not a source of calls: {', '.join(unknown)}; known: {', '.join(known)}")

    # One snapshot for every query, and the database itself refuses a write
    options = {"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
    with engine.connect().execution_options(**options) as conn:
        report = measure(conn, args.source or known)
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"Wrote {args.json}", file=sys.stderr)
    print(markdown(report))


if __name__ == "__main__":
    main()
