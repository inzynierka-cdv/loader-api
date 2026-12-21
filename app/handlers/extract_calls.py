import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, text

from app.config import settings
from app.db.session import engine
from app.extraction.client import (
    PROMPT_VERSION,
    ExtractionResult,
    Extractor,
    ExtractorMisconfigured,
    GeminiExtractor,
    TransientError,
)
from app.extraction import chapters, compact
from app.extraction.facts import apply_facts, facts_from
from app.extraction.input import load_inputs
from app.extraction.validate import validate

logger = logging.getLogger(__name__)

LOCK_KEY = "extract_calls"
# After this many failures in a row the service is down, not one call: stop and leave the rest for later
MAX_CONSECUTIVE_TRANSIENT = 3


@dataclass(frozen=True)
class Request:
    call_number: str
    input_text: str
    text_hash: str
    plan: compact.Plan | None = None

    @property
    def version(self) -> str:
        return self.plan.version if self.plan else PROMPT_VERSION


def _mode():
    if settings.extract_chapters:
        return chapters
    return compact if settings.extract_compact else None


# A previous success is current only if its facts are still applied. This also handles A -> B -> A.
_ANSWERED_SQL = text(
    """
    WITH latest AS (
        SELECT DISTINCT ON (call_number) call_number, text_hash, model, prompt_version
        FROM silver.call_extraction WHERE status = 'SUCCESS'
        ORDER BY call_number, applied_at DESC NULLS LAST, id DESC
    )
    SELECT call_number, text_hash FROM latest WHERE model = :model AND prompt_version = :prompt_version
    UNION ALL
    SELECT call_number, text_hash FROM silver.call_extraction
    WHERE status = 'FAILED' AND model = :model AND prompt_version = :prompt_version
    """
)


def pending(
    conn: Connection, model: str, limit: int, only: Sequence[str] | None = None,
    *, skipped: list[str] | None = None,
) -> list[Request]:
    mode = _mode()
    version = mode.VERSION if mode else PROMPT_VERSION
    answered = {
        (row.call_number, row.text_hash)
        for row in conn.execute(_ANSWERED_SQL, {"model": model, "prompt_version": version})
    }
    waiting = []
    for row in load_inputs(conn, only, full=mode is not None):
        plan = mode.prepare(row.input_text) if mode else None
        if plan and plan.skip:
            if skipped is not None:
                skipped.append(row.call_number)
            continue
        key = plan.cache_key if plan else row.text_hash
        if (row.call_number, key) not in answered:
            waiting.append(Request(row.call_number, plan.text if plan else row.input_text, key, plan))
            if len(waiting) >= limit:
                break
    return waiting


_CACHED_SQL = text(
    """
    SELECT output, rejected FROM silver.call_extraction
    WHERE status = 'SUCCESS' AND model = :model AND prompt_version = :version AND text_hash = :key
      AND (call_number = :number OR :share)
    ORDER BY (call_number = :number) DESC, id LIMIT 1
    """
)

_INSERT_SQL = text(
    """
    INSERT INTO silver.call_extraction (
        call_number, text_hash, model, prompt_version, status, output, rejected, error, input_tokens, output_tokens,
        requested_fields, source_hash, applied_at
    ) VALUES (
        :call_number, :text_hash, :model, :prompt_version, :status, CAST(:output AS jsonb), CAST(:rejected AS jsonb),
        :error, :input_tokens, :output_tokens, :requested_fields, :source_hash,
        CASE WHEN :status = 'SUCCESS' THEN now() END
    )
    ON CONFLICT (call_number, text_hash, model, prompt_version) DO UPDATE
    SET applied_at = excluded.applied_at
    WHERE call_extraction.status = 'SUCCESS' AND excluded.status = 'SUCCESS'
    """
)


def extract_calls(
    extractor: Extractor | None = None, limit: int | None = None, only: Sequence[str] | None = None
) -> dict[str, Any]:
    """Read the facts of calls whose text the model has not seen yet, and store them in silver.

    Runs outside the file-loading transaction on purpose: an external API with limits and latency must not
    hold a source's advisory lock. Each call commits on its own, so a stopped run keeps what it finished.
    `only` limits the run to the given call numbers (a manual retry, the tests).
    """
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if extractor is None and not settings.extract_enabled:
            logger.info("Extraction is disabled (EXTRACT_ENABLED), skipping")
            _record(conn, "SKIPPED", {"reason": "disabled"})
            return {"status": "SKIPPED", "reason": "disabled"}
        if not conn.execute(text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": LOCK_KEY}).scalar_one():
            logger.info("Another extraction is running, skipping")
            _record(conn, "SKIPPED", {"reason": "locked"})
            return {"status": "SKIPPED", "reason": "locked"}
        try:
            return _run(conn, extractor, limit or settings.extract_batch_limit, only)
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": LOCK_KEY})


def _run(conn: Connection, extractor: Extractor | None, limit: int, only: Sequence[str] | None) -> dict[str, Any]:
    run_id = conn.execute(
        text("INSERT INTO ops.runs (kind, status) VALUES ('extract_calls', 'RUNNING') RETURNING id")
    ).scalar_one()
    counts = {"succeeded": 0, "failed": 0, "postponed": 0, "facts_rejected": 0, "input_tokens": 0, "output_tokens": 0}
    model = extractor.model if extractor is not None else settings.llm_model
    mode = _mode()
    version = mode.VERSION if mode else PROMPT_VERSION
    details: dict[str, Any] = {"model": model, "prompt_version": version, "reused": 0, "rule_fields": 0, **counts}
    try:
        if extractor is None:
            extractor = GeminiExtractor.from_settings()
        skipped: list[str] = []
        waiting = pending(conn, extractor.model, limit, only, skipped=skipped)
        details["public_only"] = len(skipped)
        consecutive = 0
        for row in waiting:
            try:
                cached = conn.execute(_CACHED_SQL, {
                    "number": row.call_number, "model": model, "version": row.version, "key": row.text_hash,
                    "share": row.plan is not None,
                }).first()
                if cached:
                    details["reused"] += 1
                    result = ExtractionResult("SUCCESS", input_tokens=0, output_tokens=0)
                elif isinstance(row.plan, chapters.Plan):
                    result = extractor.extract(row.input_text, chapters=True)
                elif row.plan:
                    result = extractor.extract(row.input_text, requested=row.plan.requested)
                else:
                    result = extractor.extract(row.input_text)
            except TransientError as error:
                details["postponed"] += 1
                consecutive += 1
                logger.warning("Extraction of %s postponed: %s", row.call_number, error)
                if consecutive >= MAX_CONSECUTIVE_TRANSIENT:
                    # Overload, or a request the API refuses every time: the error says which
                    details["stopped"] = f"{consecutive} calls in a row postponed, last: {error}"
                    break
                continue
            consecutive = 0
            rejected = _store(extractor.model, row, result, cached)
            if row.plan and result.status == "SUCCESS":
                details["rule_fields"] += len(row.plan.confirmed)
            details["succeeded" if result.status == "SUCCESS" else "failed"] += 1
            details["facts_rejected"] += rejected
            details["input_tokens"] += result.input_tokens or 0
            details["output_tokens"] += result.output_tokens or 0
    except ExtractorMisconfigured as error:
        # Retrying the message cannot help: record it and let the command be acked
        logger.error("Extraction is misconfigured: %s", error)
        _close(conn, run_id, "FAILED", {**details, "error": str(error)})
        return {"status": "FAILED", **details, "error": str(error)}
    except Exception as error:
        _close(conn, run_id, "FAILED", {**details, "error": str(error)})
        raise
    # A full batch means more calls may wait for the next run
    details["batch_full"] = len(waiting) == limit
    _close(conn, run_id, "SUCCESS", details)
    logger.info("Extraction finished: %s", details)
    return {"status": "SUCCESS", **details}


def _store(model: str, row: Request, result: ExtractionResult, cached: Any = None) -> int:
    """Save the answer and, when it succeeded, replace the call's model facts: one transaction per call."""
    output, rejected = None, []
    if cached:
        output, rejected = cached.output, cached.rejected
    elif result.extraction is not None:
        output, rejected = (
            row.plan.resolve(result.extraction) if row.plan else validate(result.extraction, row.input_text)
        )
    with engine.begin() as tx:
        inserted = tx.execute(
            _INSERT_SQL,
            {
                "call_number": row.call_number,
                "text_hash": row.text_hash,
                "model": model,
                "prompt_version": row.version,
                "requested_fields": list(row.plan.requested if row.plan else compact.FIELDS),
                "source_hash": row.plan.source_hash if row.plan else row.text_hash,
                "status": result.status,
                "output": None if output is None else json.dumps(output, ensure_ascii=False),
                "rejected": json.dumps(rejected, ensure_ascii=False),
                "error": result.error,
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
            },
        ).rowcount
        # A FAILED answer keeps the facts of the last good one: stale facts beat none
        if inserted and result.status == "SUCCESS" and output is not None:
            apply_facts(tx, row.call_number, facts_from(output))
    return len(rejected)


def _record(conn: Connection, status: str, details: dict[str, Any]) -> None:
    conn.execute(
        text(
            "INSERT INTO ops.runs (kind, status, finished_at, details) "
            "VALUES ('extract_calls', :status, now(), CAST(:details AS jsonb))"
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
