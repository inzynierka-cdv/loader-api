import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from google.cloud import pubsub_v1, storage

from app.config import settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload a file to landing/ and publish OBJECT_FINALIZE")
    parser.add_argument("file", type=Path)
    parser.add_argument("--source", default="parp_calls")
    parser.add_argument(
        "--meta",
        type=Path,
        help="the <file>.meta.json that ingest writes with SINK=local: its keys become the object metadata",
    )
    args = parser.parse_args()

    if "PUBSUB_EMULATOR_HOST" not in os.environ or "STORAGE_EMULATOR_HOST" not in os.environ:
        raise SystemExit("Emulator hosts are not set; this script only targets the emulators")

    object_id = f"landing/{args.source}/{datetime.now(UTC):%Y-%m-%d}/{args.file.name}"
    blob = storage.Client().bucket(settings.gcs_bucket).blob(object_id)
    if args.meta:
        sidecar = json.loads(args.meta.read_text(encoding="utf-8"))
        content_type = sidecar.pop("content_type", None)
        blob.metadata = {key: str(value) for key, value in sidecar.items()}
        blob.upload_from_filename(args.file, content_type=content_type)
    else:
        blob.upload_from_filename(args.file)

    publisher = pubsub_v1.PublisherClient()
    topic = publisher.topic_path(settings.google_cloud_project, settings.pubsub_landing_topic)
    publisher.publish(
        topic,
        b"{}",
        eventType="OBJECT_FINALIZE",
        bucketId=settings.gcs_bucket,
        objectId=object_id,
        objectGeneration=str(blob.generation),
    ).result(timeout=10)
    print(f"Uploaded and announced {object_id}#{blob.generation}")


if __name__ == "__main__":
    main()
