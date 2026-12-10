"""The list of call pages ingest should fetch, published to the bucket ingest and the loader share.

Ingest cannot know these URLs itself: most of them come out of the listings only after the loader has
parsed them (an XLSX row's link, a portal item's path). The file sits outside landing/, so the loader's
subscriber ignores its notification. It is rewritten only when the list changes.
"""

import hashlib
import json
import logging
from functools import lru_cache

from google.cloud import storage
from sqlalchemy import Connection, text

from app.config import settings

logger = logging.getLogger(__name__)

TARGETS_PATH = "control/call_page_targets.json"


@lru_cache
def _storage_client() -> storage.Client:
    return storage.Client()


def page_targets(conn: Connection) -> list[str]:
    return list(conn.execute(text("SELECT url FROM silver.v_call_page_target ORDER BY url")).scalars())


def publish_page_targets(conn: Connection, client: storage.Client | None = None) -> dict[str, object]:
    urls = page_targets(conn)
    body = json.dumps({"urls": urls}, ensure_ascii=False, indent=1).encode("utf-8")
    digest = hashlib.sha256(body).hexdigest()
    bucket = (client or _storage_client()).bucket(settings.gcs_bucket)
    current = bucket.get_blob(TARGETS_PATH)
    if current is not None and (current.metadata or {}).get("sha256") == digest:
        return {"urls": len(urls), "changed": False}
    blob = bucket.blob(TARGETS_PATH)
    blob.metadata = {"sha256": digest}
    blob.upload_from_string(body, content_type="application/json")
    logger.info("Published %d call page targets to gs://%s/%s", len(urls), settings.gcs_bucket, TARGETS_PATH)
    return {"urls": len(urls), "changed": True}
