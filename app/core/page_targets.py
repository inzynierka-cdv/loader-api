"""The lists of URLs ingest should fetch, published to the bucket ingest and the loader share.

Ingest cannot know these URLs itself: most of them come out of what the loader has parsed (an XLSX row's link,
a portal item's path, the documents a call page lists). Each list is a view and a path under control/. The files
sit outside landing/, so the loader's subscriber ignores their notifications. A file is rewritten only when its
list changes.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from functools import lru_cache

from google.cloud import storage
from sqlalchemy import Connection, text

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TargetList:
    name: str
    # A view with one column, url
    view: str
    path: str


TARGET_LISTS = (
    TargetList("call_page", "silver.v_call_page_fetch_target", "control/call_page_targets.json"),
    TargetList("call_document", "silver.v_call_document_target", "control/call_document_targets.json"),
)


@lru_cache
def _storage_client() -> storage.Client:
    return storage.Client()


def targets(conn: Connection, target_list: TargetList) -> list[str]:
    # The view's name comes from the constant above, never from input
    return list(conn.execute(text(f"SELECT url FROM {target_list.view} ORDER BY url")).scalars())


def publish_targets(
    conn: Connection, target_list: TargetList, client: storage.Client | None = None
) -> dict[str, object]:
    urls = targets(conn, target_list)
    body = json.dumps({"urls": urls}, ensure_ascii=False, indent=1).encode("utf-8")
    digest = hashlib.sha256(body).hexdigest()
    bucket = (client or _storage_client()).bucket(settings.gcs_bucket)
    current = bucket.get_blob(target_list.path)
    if current is not None and (current.metadata or {}).get("sha256") == digest:
        return {"urls": len(urls), "changed": False}
    blob = bucket.blob(target_list.path)
    blob.metadata = {"sha256": digest}
    blob.upload_from_string(body, content_type="application/json")
    logger.info("Published %d %s targets to gs://%s/%s", len(urls), target_list.name, settings.gcs_bucket,
                target_list.path)
    return {"urls": len(urls), "changed": True}
