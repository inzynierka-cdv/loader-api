from typing import Any

from sqlalchemy import Connection, text

from app.core.contracts import TableSpec

Row = dict[str, Any]


def apply_load_mode(conn: Connection, spec: TableSpec, rows: list[Row]) -> None:
    if not rows:
        return
    if spec.load_mode == "upsert":
        _upsert(conn, spec, rows)
    elif spec.load_mode == "snapshot_scoped":
        _upsert(conn, spec, rows)
        _deactivate_missing(conn, spec, rows)
    elif spec.load_mode == "scd2":
        _scd2(conn, spec, rows)
    elif spec.load_mode == "insert_if_new":
        _insert(conn, spec, rows, "DO NOTHING")


def _insert(conn: Connection, spec: TableSpec, rows: list[Row], conflict_action: str, key: list[str] | None = None) -> None:
    columns = list(rows[0])
    conflict_key = ", ".join(key or spec.key)
    conn.execute(
        text(
            f"INSERT INTO {spec.table} AS t ({', '.join(columns)}) "
            f"VALUES ({', '.join(f':{column}' for column in columns)}) "
            f"ON CONFLICT ({conflict_key}) {conflict_action}"
        ),
        rows,
    )


def _upsert(conn: Connection, spec: TableSpec, rows: list[Row]) -> None:
    assignments = []
    for column in rows[0]:
        if column in spec.key or column in spec.insert_only:
            continue
        if column in spec.keep_if_null:
            assignments.append(f"{column} = COALESCE(EXCLUDED.{column}, t.{column})")
        else:
            assignments.append(f"{column} = EXCLUDED.{column}")
    if spec.track_updated_at:
        assignments.append(
            "_updated_at = CASE WHEN t._row_hash IS DISTINCT FROM EXCLUDED._row_hash "
            "THEN now() ELSE t._updated_at END"
        )
    _insert(conn, spec, rows, f"DO UPDATE SET {', '.join(assignments)}")


def _deactivate_missing(conn: Connection, spec: TableSpec, rows: list[Row]) -> None:
    scope = {column: rows[0][column] for column in spec.scope}
    condition = " AND ".join(f"{column} = :{column}" for column in spec.scope)
    active = conn.execute(
        text(f"SELECT {', '.join(spec.key)} FROM {spec.table} WHERE is_active AND {condition}"),
        scope,
    ).mappings()
    seen = {tuple(row[column] for column in spec.key) for row in rows}
    missing = [dict(row) for row in active if tuple(row[column] for column in spec.key) not in seen]
    if missing:
        key_condition = " AND ".join(f"{column} = :{column}" for column in spec.key)
        conn.execute(text(f"UPDATE {spec.table} SET is_active = false WHERE {key_condition}"), missing)


def _scd2(conn: Connection, spec: TableSpec, rows: list[Row]) -> None:
    slot = " AND ".join(f"{column} = :{column}" for column in spec.scd2.slot)
    version = spec.scd2.version_key
    conn.execute(
        text(
            f"UPDATE {spec.table} SET valid_to = :valid_from "
            f"WHERE {slot} AND valid_to IS NULL AND {version} <> :{version}"
        ),
        rows,
    )
    # A hash that comes back after another version reopens its row, because the key allows one row per hash
    _insert(conn, spec, rows, "DO UPDATE SET valid_to = NULL", key=[*spec.scd2.slot, version])
