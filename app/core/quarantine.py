import json
from datetime import UTC, datetime

from google.cloud import storage


def quarantine(bucket: storage.Bucket, object_id: str, content: bytes, error: str) -> str:
    target = object_id.replace("landing/", "quarantine/", 1)
    bucket.blob(target).upload_from_string(content)
    report = {"source_path": object_id, "error": error, "quarantined_at": datetime.now(UTC).isoformat()}
    bucket.blob(f"{target}.error.json").upload_from_string(
        json.dumps(report, ensure_ascii=False), content_type="application/json"
    )
    return target
