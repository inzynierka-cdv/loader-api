import hashlib
import json
import re
from functools import lru_cache
from typing import Any

from jsonpath_ng.ext import parse
from sqlalchemy import Connection, text

from app.core.contracts import Contract, TableSpec
from app.core.load_modes import apply_load_mode

Row = dict[str, Any]


class RejectedFile(Exception):
    """A deterministic problem with the file: retrying will not help, so it goes to quarantine."""


@lru_cache
def _compiled(path: str):
    return parse(path)


def _values(path: str, document: Any) -> list[Any]:
    return [match.value for match in _compiled(path).find(document)]


def _resolve(path: str, manifest: Row, item: Any) -> Any:
    # `$` points at the whole manifest, `@` at the current item of `from`
    found = _values("$" + path[1:], item if path.startswith("@") else manifest)
    return found[0] if found else None


def build_rows(spec: TableSpec, manifest: Row, file_id: int) -> list[Row]:
    rows = []
    for item in _values(spec.from_path, manifest):
        row = {column: _resolve(path, manifest, item) for column, path in spec.map.items()}
        row |= spec.constants
        for column, value_map in spec.value_maps.items():
            row[column] = value_map.values.get(row[value_map.from_column], value_map.default)
        if spec.row_hash_exclude is not None:
            hashed = {k: v for k, v in row.items() if k not in spec.row_hash_exclude}
            encoded = json.dumps(hashed, sort_keys=True, default=str).encode()
            row["_row_hash"] = hashlib.sha256(encoded).hexdigest()
        if spec.with_file_id:
            row["_file_id"] = file_id
        rows.append(row)
    return rows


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
    condition = " AND ".join(f"{column} = :{column}" for column in spec.scope)
    active = conn.execute(
        text(f"SELECT count(*) FROM {spec.table} WHERE is_active AND {condition}"),
        {column: rows[0][column] for column in spec.scope},
    ).scalar_one()
    if len(rows) < active * ratio:
        raise RejectedFile(f"max_drop_ratio failed: {spec.table} has {len(rows)} of {active} active rows")


def load_file(conn: Connection, file_id: int, contract: Contract, manifest: Any) -> None:
    if not isinstance(manifest, dict):
        raise RejectedFile("Manifest is not a JSON object")
    if manifest.get("manifest_version") not in contract.accept_manifest_versions:
        raise RejectedFile(f"Unsupported manifest_version: {manifest.get('manifest_version')!r}")

    conn.execute(
        text(
            f"INSERT INTO {contract.raw_table} (_file_id, _row_num, payload) "
            "VALUES (:file_id, 1, CAST(:payload AS jsonb))"
        ),
        {"file_id": file_id, "payload": json.dumps(manifest, ensure_ascii=False)},
    )

    rows_by_table = {spec.table: build_rows(spec, manifest, file_id) for spec in contract.core}
    check_quality(conn, contract, rows_by_table)
    for spec in contract.core:
        apply_load_mode(conn, spec, rows_by_table[spec.table])

    conn.execute(
        text(
            "UPDATE ops.files SET status = 'CORE_MERGED', merged_at = now(), error = NULL, "
            "contract_sha256 = :contract_sha256 WHERE id = :file_id"
        ),
        {"file_id": file_id, "contract_sha256": contract.sha256},
    )
