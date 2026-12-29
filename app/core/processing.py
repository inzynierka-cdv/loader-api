import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from jsonpath_ng.ext import parse
from sqlalchemy import Connection, text

from app.core.call_identity import Observation, Subject
from app.core.cleaning import CleanError, apply_steps, derive_value
from app.core.contracts import Contract, TableSpec
from app.core.db_load import insert_rejected, load_raw
from app.core.load_modes import apply_load_mode, scope_is_stale

Row = dict[str, Any]


class RejectedFile(Exception):
    """A deterministic problem with the file: retrying will not help, so it goes to quarantine."""


@dataclass
class Rejection:
    row_num: int
    reason: str
    payload: Any


@dataclass
class TableRows:
    rows: list[Row] = field(default_factory=list)
    rejected: list[Rejection] = field(default_factory=list)
    duplicates: int = 0
    # Values that could not be cleaned and were stored as NULL: column -> count
    nulled: dict[str, int] = field(default_factory=dict)


@lru_cache
def _compiled(path: str):
    return parse(path)


def _values(path: str, document: Any) -> list[Any]:
    return [match.value for match in _compiled(path).find(document)]


def _resolve_one(path: str, manifest: Row, item: Any) -> Any:
    # `$` points at the whole document, `@` at the current item of `from`
    found = _values("$" + path[1:], item if path.startswith("@") else manifest)
    return found[0] if found else None


def _resolve(path: str | list[str], manifest: Row, item: Any) -> Any:
    if isinstance(path, str):
        return _resolve_one(path, manifest, item)
    for candidate in path:
        value = _resolve_one(candidate, manifest, item)
        if value is not None and value != "":
            return value
    return None


def _row_hash(spec: TableSpec, row: Row) -> str:
    hashed = {k: v for k, v in row.items() if k not in (spec.row_hash_exclude or [])}
    return hashlib.sha256(json.dumps(hashed, sort_keys=True, default=str).encode()).hexdigest()


def _check_row(spec: TableSpec, row: Row) -> str | None:
    for column in spec.required:
        if row.get(column) is None:
            return f"{column} is empty"
    for check in spec.checks:
        value = row.get(check.column)
        if value is None:
            continue
        if check.regex is not None and not re.fullmatch(check.regex, str(value)):
            return f"{check.column}={value!r} does not match {check.regex}"
        if check.min is not None and value < check.min:
            return f"{check.column}={value!r} is below {check.min}"
        if check.max is not None and value > check.max:
            return f"{check.column}={value!r} is above {check.max}"
        if check.gte_column is not None and row.get(check.gte_column) is not None and value < row[check.gte_column]:
            return f"{check.column}={value!r} is before {check.gte_column}={row[check.gte_column]!r}"
    return None


def _build_row(spec: TableSpec, document: Row, item: Any, file_id: int, result: TableRows) -> Row | str:
    """The cleaned row, or the reason it has to be rejected."""
    row = {column: _resolve(path, document, item) for column, path in spec.map.items()}
    row |= spec.constants
    for column, steps in spec.clean.items():
        try:
            row[column] = apply_steps(row.get(column), steps)
        except CleanError as error:
            if column in spec.required:
                return f"{column}: {error}"
            row[column] = None
            result.nulled[column] = result.nulled.get(column, 0) + 1
    for column, value_map in spec.value_maps.items():
        row[column] = value_map.values.get(row[value_map.from_column], value_map.default)
    for column, path in spec.defaults.items():
        if row.get(column) is None:
            row[column] = _resolve(path, document, item)
    for column, rule in spec.derive.items():
        try:
            row[column] = derive_value(rule, row, row.get(column))
        except CleanError as error:
            return f"{column}: {error}"
    if (reason := _check_row(spec, row)) is not None:
        return reason
    for column in spec.scratch:
        row.pop(column, None)
    if spec.row_hash_exclude is not None:
        row["_row_hash"] = _row_hash(spec, row)
    if spec.with_file_id:
        row["_file_id"] = file_id
    return row


@dataclass
class BuiltRow:
    """A cleaned row next to the record it came from, before rows with the same key are collapsed."""

    position: int
    item: Any
    row: Row


def build_every_row(spec: TableSpec, document: Row, file_id: int, result: TableRows) -> Iterator[BuiltRow]:
    """Each accepted row of the document, repeated keys included; rejected ones go to `result.rejected`."""
    if spec.only_if and _resolve(spec.only_if, document, None) in (None, ""):
        return
    for position, item in enumerate(_values(spec.from_path, document), start=1):
        row = _build_row(spec, document, item, file_id, result)
        if isinstance(row, str):
            result.rejected.append(Rejection(position, row, item))
        else:
            yield BuiltRow(position, item, row)


def subject_of(spec: TableSpec, entry: BuiltRow, observation: Observation) -> Subject:
    """What the record says about its identity, by the contract's `identity`."""
    identity = spec.identity
    if identity is None:
        raise ValueError(f"{spec.table} has no identity in its contract")
    identifier = None
    if identity.id is not None:
        path = identity.id
        identifier = _resolve_one(path, {}, entry.item) if path.startswith("@") else entry.row.get(path)
    block = tuple(None if entry.row.get(c) is None else str(entry.row[c]).casefold() for c in identity.block)
    return Subject(observation, None if identifier in (None, "") else str(identifier), block)


def build_table(spec: TableSpec, document: Row, file_id: int) -> TableRows:
    result = TableRows()
    kept: dict[tuple, int] = {}
    for entry in build_every_row(spec, document, file_id, result):
        built = entry.row
        if spec.dedup_in_file and spec.key:
            key = tuple(built.get(column) for column in spec.key)
            if key in kept:
                result.rows[kept[key]] = built
                result.duplicates += 1
                continue
            kept[key] = len(result.rows)
        result.rows.append(built)
    total = len(result.rows) + len(result.rejected) + result.duplicates
    if total and len(result.rejected) / total > spec.max_reject_ratio:
        raise RejectedFile(
            f"{spec.table}: {len(result.rejected)} of {total} rows rejected, e.g. {result.rejected[0].reason}"
        )
    return result


def build_rows(spec: TableSpec, manifest: Row, file_id: int) -> list[Row]:
    return build_table(spec, manifest, file_id).rows


def check_quality(conn: Connection, contract: Contract, rows_by_table: dict[str, list[Row]]) -> None:
    all_rows = [row for rows in rows_by_table.values() for row in rows]
    specs = {spec.table: spec for spec in contract.core}

    for rule in contract.quality:
        for column in rule.not_null or []:
            if not rows_by_table[contract.core[0].table] or any(
                column in row and row[column] is None for row in all_rows
            ):
                raise RejectedFile(f"not_null failed: {column}")
        for column, pattern in (rule.regex or {}).items():
            for row in all_rows:
                if column in row and not re.fullmatch(pattern, str(row[column])):
                    raise RejectedFile(f"regex failed: {column}={row[column]!r}")
        for table, minimum in (rule.min_rows or {}).items():
            if len(rows_by_table[table]) < minimum:
                raise RejectedFile(f"min_rows failed: {table} has {len(rows_by_table[table])}")
        for table, ratio in (rule.max_drop_ratio or {}).items():
            _check_drop_ratio(conn, specs[table], rows_by_table[table], ratio)


def _check_drop_ratio(conn: Connection, spec: TableSpec, rows: list[Row], ratio: float) -> None:
    if not rows:
        return
    # A smaller older snapshot is not a real drop; the newer one already won
    same_scope = rows
    if spec.scope:
        same_scope = [row for row in rows if all(row[column] == rows[0][column] for column in spec.scope)]
    if scope_is_stale(conn, spec, same_scope):
        return
    condition = " AND ".join(f"{column} = :{column}" for column in spec.scope)
    active = conn.execute(
        text(f"SELECT count(*) FROM {spec.table} WHERE is_active AND {condition}"),
        {column: rows[0][column] for column in spec.scope},
    ).scalar_one()
    if len(rows) < active * ratio:
        raise RejectedFile(f"max_drop_ratio failed: {spec.table} has {len(rows)} of {active} active rows")


def load_file(conn: Connection, file_id: int, contract: Contract, manifest: Any) -> None:
    """Manifest contracts: the whole file is one JSON document with a `manifest_version`."""
    if not isinstance(manifest, dict):
        raise RejectedFile("Manifest is not a JSON object")
    if manifest.get("manifest_version") not in contract.accept_manifest_versions:
        raise RejectedFile(f"Unsupported manifest_version: {manifest.get('manifest_version')!r}")
    _merge(conn, file_id, contract, manifest, [manifest])


def load_records(conn: Connection, file_id: int, contract: Contract, records: list[Row], file_meta: Row) -> None:
    """Record contracts: the parser produced one dict per record; `$.file` holds what is known about the file."""
    _merge(conn, file_id, contract, {"file": file_meta, "records": records}, records)


def _merge(conn: Connection, file_id: int, contract: Contract, document: Row, raw_payloads: list[Row]) -> None:
    load_raw(conn, contract.raw_table, file_id, raw_payloads)

    if contract.passthrough:
        _finish(conn, file_id, contract, "RAW_LOADED", len(raw_payloads), 0)
        return

    tables = {spec.table: build_table(spec, document, file_id) for spec in contract.core}
    check_quality(conn, contract, {table: built.rows for table, built in tables.items()})
    rejected = 0
    for spec in contract.core:
        built = tables[spec.table]
        insert_rejected(conn, file_id, spec.table, [(r.row_num, r.reason, r.payload) for r in built.rejected])
        rejected += len(built.rejected)
        apply_load_mode(conn, spec, built.rows)
    _finish(conn, file_id, contract, "CORE_MERGED", len(raw_payloads), rejected)


def _finish(conn: Connection, file_id: int, contract: Contract, status: str, parsed: int, rejected: int) -> None:
    conn.execute(
        text(
            "UPDATE ops.files SET status = :status, merged_at = now(), error = NULL, "
            "contract_sha256 = :contract_sha256, rows_parsed = :parsed, rows_rejected = :rejected "
            "WHERE id = :file_id"
        ),
        {
            "file_id": file_id,
            "status": status,
            "contract_sha256": contract.sha256,
            "parsed": parsed,
            "rejected": rejected,
        },
    )
