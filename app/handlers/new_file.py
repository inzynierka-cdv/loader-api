import hashlib
import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from google.api_core.exceptions import NotFound
from google.cloud import storage
from google.cloud.pubsub_v1.subscriber.message import Message
from sqlalchemy import Connection, text
from sqlalchemy.exc import DataError, IntegrityError

from app.core.contracts import Contract
from app.core.parsers import ParseError, parse_records
from app.core.processing import RejectedFile, load_file, load_records
from app.core.quarantine import quarantine
from app.core.registry import CONTRACTS
from app.db.session import engine

logger = logging.getLogger(__name__)

LANDING_PATH = re.compile(r"landing/(?P<source>[^/]+)/[^/]+/[^/]+")
FINAL_STATUSES = ("RAW_LOADED", "CORE_MERGED", "PUBLISHED", "SKIPPED_DUPLICATE", "QUARANTINED")


@lru_cache
def _storage_client() -> storage.Client:
    return storage.Client()


def handle_message(message: Message) -> None:
    attributes = message.attributes
    bucket = attributes.get("bucketId")
    object_id = attributes.get("objectId", "")
    generation = attributes.get("objectGeneration")
    match = LANDING_PATH.fullmatch(object_id)

    if attributes.get("eventType") != "OBJECT_FINALIZE" or not (bucket and generation and match):
        logger.info("Ignoring message %s: %s", message.message_id, dict(attributes))
        return
    process_file(bucket, object_id, generation, match["source"])


def process_file(bucket_name: str, object_id: str, generation: str, source: str) -> None:
    file_id = _register(source, bucket_name, object_id, generation)
    if file_id is None:
        logger.info("Skipping already processed %s#%s", object_id, generation)
        return

    bucket = _storage_client().bucket(bucket_name)
    blob = bucket.get_blob(object_id, generation=int(generation))
    if blob is None:
        logger.error("Object %s#%s does not exist", object_id, generation)
        _finish(file_id, "FAILED", "Object not found")
        return
    try:
        content = blob.download_as_bytes()
    except NotFound:
        logger.error("Object %s#%s vanished while downloading", object_id, generation)
        _finish(file_id, "FAILED", "Object not found")
        return
    sha256 = hashlib.sha256(content).hexdigest()
    metadata = dict(blob.metadata or {})
    landed_at = blob.time_created or datetime.now(UTC)

    try:
        contract = CONTRACTS.get(source)
        if contract is None:
            raise RejectedFile(f"No contract for source {source}")
        meta = file_meta(bucket_name, object_id, generation, file_id, metadata, landed_at, sha256)
        prepared = _prepare(contract, content, meta)

        with engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:source))"), {"source": source})
            conn.execute(
                text(
                    "UPDATE ops.files SET sha256 = :sha256, object_metadata = CAST(:metadata AS jsonb), "
                    "landed_at = :landed_at WHERE id = :id"
                ),
                {"sha256": sha256, "metadata": json.dumps(metadata), "landed_at": landed_at, "id": file_id},
            )
            # Another thread may have handled a redelivery of this file while we waited for the lock
            if _is_final(conn, file_id):
                return
            if _is_duplicate(conn, file_id, sha256):
                _set_status(conn, file_id, "SKIPPED_DUPLICATE", None)
                logger.info("Skipping duplicate content of %s", object_id)
                return
            prepared(conn)
    except (RejectedFile, IntegrityError, DataError) as error:
        reason = str(getattr(error, "orig", error))
        target = quarantine(bucket, object_id, content, reason)
        _finish(file_id, "QUARANTINED", reason, sha256)
        logger.warning("Quarantined %s as %s: %s", object_id, target, reason)
    else:
        logger.info("Processed %s", object_id)


def file_meta(
    bucket: str,
    path: str,
    generation: str,
    file_id: int,
    metadata: dict[str, str],
    landed_at: datetime,
    sha256: str | None = None,
) -> dict[str, Any]:
    """What contracts can read under `$.file`: the object metadata that ingest sets, plus what we know ourselves.

    `sha256` is of the bytes as the loader read them, so it wins over the one ingest wrote in the metadata.
    """
    meta = {
        # Files that did not come from ingest have no run; the file itself then stands in for it
        "run_id": f"file-{file_id}",
        "source_url": f"gs://{bucket}/{path}",
        **metadata,
        "landed_at": landed_at.isoformat(),
        "bucket": bucket,
        "path": path,
        "generation": generation,
        "file_id": file_id,
    }
    if sha256:
        meta["sha256"] = sha256
    return meta


def _prepare(contract: Contract, content: bytes, meta: dict[str, Any]) -> Callable[[Connection], None]:
    """Parse outside the transaction, so that the advisory lock is held only while writing."""
    if contract.is_manifest:
        try:
            manifest = json.loads(content)
        except ValueError as error:
            raise RejectedFile(f"Invalid JSON: {error}") from error
        return lambda conn: load_file(conn, meta["file_id"], contract, manifest)
    try:
        records = parse_records(contract, content, meta.get("source_url"))
    except ParseError as error:
        raise RejectedFile(str(error)) from error
    return lambda conn: load_records(conn, meta["file_id"], contract, records, meta)


def _register(source: str, bucket: str, path: str, generation: str) -> int | None:
    with engine.begin() as conn:
        params = {"source": source, "bucket": bucket, "path": path, "generation": generation}
        conn.execute(
            text(
                "INSERT INTO ops.files (source, bucket, path, generation) "
                "VALUES (:source, :bucket, :path, :generation) "
                "ON CONFLICT (path, generation) DO NOTHING"
            ),
            params,
        )
        file_id = conn.execute(
            text("SELECT id FROM ops.files WHERE path = :path AND generation = :generation"), params
        ).scalar_one()
        return None if _is_final(conn, file_id) else file_id


def _is_final(conn: Connection, file_id: int) -> bool:
    status = conn.execute(text("SELECT status FROM ops.files WHERE id = :id"), {"id": file_id}).scalar_one()
    return status in FINAL_STATUSES


def _is_duplicate(conn: Connection, file_id: int, sha256: str) -> bool:
    return conn.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM ops.files WHERE sha256 = :sha256 AND id <> :id "
            "AND status IN ('RAW_LOADED', 'CORE_MERGED', 'PUBLISHED'))"
        ),
        {"sha256": sha256, "id": file_id},
    ).scalar_one()


def _set_status(conn: Connection, file_id: int, status: str, error: str | None) -> None:
    conn.execute(
        text("UPDATE ops.files SET status = :status, error = :error WHERE id = :id"),
        {"status": status, "error": error, "id": file_id},
    )


def _finish(file_id: int, status: str, error: str, sha256: str | None = None) -> None:
    with engine.begin() as conn:
        _set_status(conn, file_id, status, error)
        conn.execute(
            text("UPDATE ops.files SET sha256 = COALESCE(:sha256, sha256) WHERE id = :id"),
            {"sha256": sha256, "id": file_id},
        )
