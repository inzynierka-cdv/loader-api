import json
import logging
import re
from typing import Any

from sqlalchemy import Connection, text

from app.core.offer_resolution import resolve_offers
from app.core.page_targets import TARGET_LISTS, TargetList, publish_targets
from app.core.registry import CONTRACTS
from app.db.session import engine

logger = logging.getLogger(__name__)

MART_NAME = re.compile(r"mart_[a-z][a-z0-9_]*")
LOCK_KEY = "refresh_marts"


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
        # Every mart groups listings by offer, so the offers are settled first, in a transaction of their own
        with engine.begin() as tx:
            offers = resolve_offers(tx)
        refreshed = []
        for mart in declared_marts():
            populated = conn.execute(
                text("SELECT ispopulated FROM pg_matviews WHERE schemaname = 'gold' AND matviewname = :name"),
                {"name": mart},
            ).scalar_one_or_none()
            if populated is None:
                # Publishing files that no mart includes would be a lie
                raise RuntimeError(f"Mart gold.{mart} is declared in a contract but does not exist")
            # CONCURRENTLY keeps readers working but needs a populated view
            mode = "CONCURRENTLY " if populated else ""
            conn.exec_driver_sql(f"REFRESH MATERIALIZED VIEW {mode}gold.{mart}")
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
    details = {
        "offers": offers,
        "marts": refreshed,
        "files_published": published,
        "targets": {target_list.name: _publish_targets(conn, target_list) for target_list in TARGET_LISTS},
        "parser_drift": _parser_drift(conn),
    }
    _close(conn, run_id, "SUCCESS", details)
    logger.info("Refreshed %s, published %d files", refreshed, published)
    return {"status": "SUCCESS", **details}


def _publish_targets(conn: Connection, target_list: TargetList) -> dict[str, object]:
    """Tell ingest what to fetch. Best effort: a bucket hiccup must not fail a done refresh."""
    try:
        return publish_targets(conn, target_list)
    except Exception as error:
        logger.warning("Could not publish the %s targets: %s", target_list.name, error)
        return {"error": str(error)}


def _parser_drift(conn: Connection) -> dict[str, int]:
    """Pages a site's reader no longer understands, per site (schema drift detection).

    A warning in the log, which Cloud Monitoring (Ops Agent) turns into an alert: a changed page template makes the
    reader lose facts without failing.
    """
    drift = {
        row.site: row.pages
        for row in conn.execute(text("SELECT site, count(DISTINCT url) AS pages FROM ops.v_parser_drift GROUP BY 1"))
    }
    if drift:
        logger.warning("Parser drift: site readers missed required fields on %s", drift)
    return drift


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
