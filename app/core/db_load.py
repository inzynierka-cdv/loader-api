import json
import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection

RAW_TABLE_PATTERN = r"bronze\.[a-z][a-z0-9_]*"


def _check_table(name: str) -> None:
    if not re.fullmatch(RAW_TABLE_PATTERN, name):
        raise ValueError(f"not a bronze table name: {name!r}")


def _dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def load_raw(conn: Connection, table: str, file_id: int, payloads: Iterable[Any]) -> int:
    """COPY the records into the raw table on the connection of the current transaction, so a rollback removes them."""
    _check_table(table)
    count = 0
    cursor = conn.connection.cursor()
    try:
        with cursor.copy(f"COPY {table} (_file_id, _row_num, payload) FROM STDIN") as copy:
            for count, payload in enumerate(payloads, start=1):
                copy.write_row((file_id, count, _dumps(payload)))
    finally:
        cursor.close()
    return count


def insert_rejected(conn: Connection, file_id: int, table: str, rejected: list[tuple[int, str, Any]]) -> None:
    """Row-level rejects: the file is still merged, these rows are kept apart with the reason."""
    if not rejected:
        return
    cursor = conn.connection.cursor()
    try:
        with cursor.copy(
            "COPY ops.rejected_rows (file_id, table_name, row_num, reason, payload) FROM STDIN"
        ) as copy:
            for row_num, reason, payload in rejected:
                copy.write_row((file_id, table, row_num, reason, _dumps(payload)))
    finally:
        cursor.close()
