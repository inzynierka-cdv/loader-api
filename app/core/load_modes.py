import logging
from typing import Any

from sqlalchemy import Connection, text

from app.core.contracts import TableSpec

logger = logging.getLogger(__name__)

Row = dict[str, Any]


def apply_load_mode(conn: Connection, spec: TableSpec, rows: list[Row]) -> None:
    if not rows:
        return
    if spec.load_mode == "upsert":
        _upsert(conn, spec, rows)
    elif spec.load_mode == "snapshot_scoped":
        for group in _scoped_groups(spec, rows):
            # A later snapshot already covers this scope: inserting or deactivating from this file would undo it
            if scope_is_stale(conn, spec, group):
                logger.info("Skipping stale snapshot of %s", spec.table)
                continue
            _upsert(conn, spec, group)
            _deactivate_missing(conn, spec, group)
    elif spec.load_mode == "scd2":
        _scd2(conn, spec, rows)
    elif spec.load_mode == "insert_if_new":
        _insert(conn, spec, rows, "DO NOTHING")


def scope_is_stale(conn: Connection, spec: TableSpec, rows: list[Row]) -> bool:
    """True when this scope was already stored from a strictly later observation."""
    if not rows or not spec.event_time:
        return False
    times = [row[spec.event_time] for row in rows if row.get(spec.event_time) is not None]
    if not times:
        return False
    if spec.scope:
        condition = " AND ".join(f"{column} = :{column}" for column in spec.scope)
        params: dict[str, Any] = {column: rows[0][column] for column in spec.scope}
    else:
        condition = "TRUE"
        params = {}
    params["incoming"] = min(times)
    newer = conn.execute(
        text(f"SELECT max({spec.event_time}) > :incoming FROM {spec.table} WHERE {condition}"),
        params,
    ).scalar_one()
    return bool(newer)


def _scoped_groups(spec: TableSpec, rows: list[Row]) -> list[list[Row]]:
    if not spec.scope:
        return [rows]
    groups: dict[tuple, list[Row]] = {}
    for row in rows:
        groups.setdefault(tuple(row[column] for column in spec.scope), []).append(row)
    return list(groups.values())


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
    action = f"DO UPDATE SET {', '.join(assignments)}"
    # Equal time still applies: two files can share a timestamp, and a replay of the same one must land
    if spec.event_time:
        action += f" WHERE t.{spec.event_time} <= EXCLUDED.{spec.event_time}"
    _insert(conn, spec, rows, action)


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
    """Append an episode. The same open hash is left as it is; an older observation is ignored.

    A hash that comes back after another version is a new row. The primary key is (slot, event time),
    so the earlier episode keeps the interval it already had.
    """
    event = spec.event_time
    version = spec.scd2.version_key
    slot = " AND ".join(f"t.{column} = :{column}" for column in spec.scd2.slot)
    # Close first. Inserting the next open row while the previous one is still open breaks the partial unique index.
    conn.execute(
        text(
            f"UPDATE {spec.table} AS t SET valid_to = :{event} "
            f"WHERE {slot} AND t.valid_to IS NULL AND t.{version} <> :{version} "
            f"AND :{event} > t.{event}"
        ),
        rows,
    )
    columns = list(rows[0])
    conflict_key = ", ".join([*spec.scd2.slot, event])
    conn.execute(
        text(
            f"INSERT INTO {spec.table} ({', '.join(columns)}) "
            f"SELECT {', '.join(f':{column}' for column in columns)} "
            f"WHERE NOT EXISTS ("
            f"SELECT 1 FROM {spec.table} AS t "
            f"WHERE {slot} AND t.valid_to IS NULL "
            f"AND (t.{version} = :{version} OR t.{event} >= :{event})"
            f") "
            f"ON CONFLICT ({conflict_key}) DO NOTHING"
        ),
        rows,
    )
