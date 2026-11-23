import json
import logging
import re
from typing import Any

from google.cloud.pubsub_v1.subscriber.message import Message
from sqlalchemy import Connection, text

from app.core.registry import CONTRACTS
from app.db.session import engine

logger = logging.getLogger(__name__)

MART_NAME = re.compile(r"mart_[a-z][a-z0-9_]*")
LOCK_KEY = "refresh_marts"


def handle_command(message: Message) -> None:
    """A scheduler message: `{"cmd": "refresh_marts"}`. Unknown commands are logged and dropped."""
    try:
        command = json.loads(message.data).get("cmd")
    except (ValueError, AttributeError):
        command = None
    if command != "refresh_marts":
        logger.warning("Ignoring command message %s: %r", message.message_id, message.data[:200])
        return
    refresh_marts()


def declared_marts() -> list[str]:
    """Every mart named in a contract, once, in a stable order."""
    names = {name for contract in CONTRACTS.values() for name in contract.marts}
    for name in names:
        if not MART_NAME.fullmatch(name):
            raise ValueError(f"Invalid mart name {name!r}")
    return sorted(names)


def refresh_marts() -> dict[str, Any]:
    """Refresh the marts and mark the files they now include as PUBLISHED.

    The marts derive status from `now()`, so all of them are refreshed on every run, not only those whose
    sources got new files. Files merged after `t0` are left for the next run: the refresh may not have seen them.
    """
    # Autocommit: the session-level lock and the refreshes must not share one long transaction
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if not conn.execute(text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": LOCK_KEY}).scalar_one():
            logger.info("Another mart refresh is running, skipping")
            _record(conn, "SKIPPED", {"reason": "locked"})
            return {"status": "SKIPPED"}
        try:
            return _refresh(conn)
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": LOCK_KEY})


def _refresh(conn: Connection) -> dict[str, Any]:
    run_id = conn.execute(
        text("INSERT INTO ops.runs (kind, status) VALUES ('refresh_marts', 'RUNNING') RETURNING id")
    ).scalar_one()
    try:
        t0 = conn.execute(text("SELECT now()")).scalar_one()
        refreshed = []
        for mart in declared_marts():
            populated = conn.execute(
                text("SELECT ispopulated FROM pg_matviews WHERE schemaname = 'marts' AND matviewname = :name"),
                {"name": mart},
            ).scalar_one_or_none()
            if populated is None:
                # Publishing files that no mart includes would be a lie
                raise RuntimeError(f"Mart marts.{mart} is declared in a contract but does not exist")
            # CONCURRENTLY keeps readers working but needs a populated view
            mode = "CONCURRENTLY " if populated else ""
            conn.exec_driver_sql(f"REFRESH MATERIALIZED VIEW {mode}marts.{mart}")
            refreshed.append(mart)

        published = conn.execute(
            text(
                "UPDATE ops.files SET status = 'PUBLISHED' "
                "WHERE status = 'CORE_MERGED' AND merged_at <= :t0"
            ),
            {"t0": t0},
        ).rowcount
    except Exception as error:
        _close(conn, run_id, "FAILED", {"error": str(error)})
        raise
    details = {"marts": refreshed, "files_published": published}
    _close(conn, run_id, "SUCCESS", details)
    logger.info("Refreshed %s, published %d files", refreshed, published)
    return {"status": "SUCCESS", **details}


def _record(conn: Connection, status: str, details: dict[str, Any]) -> None:
    conn.execute(
        text(
            "INSERT INTO ops.runs (kind, status, finished_at, details) "
            "VALUES ('refresh_marts', :status, now(), CAST(:details AS jsonb))"
        ),
        {"status": status, "details": json.dumps(details)},
    )


def _close(conn: Connection, run_id: int, status: str, details: dict[str, Any]) -> None:
    conn.execute(
        text(
            "UPDATE ops.runs SET status = :status, finished_at = now(), details = CAST(:details AS jsonb) "
            "WHERE id = :id"
        ),
        {"status": status, "details": json.dumps(details), "id": run_id},
    )
