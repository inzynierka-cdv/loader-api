import os

from google.api_core.exceptions import AlreadyExists, Conflict
from google.cloud import pubsub_v1, storage

from app.config import settings

ACK_DEADLINE_SECONDS = 600


def main() -> None:
    # On GCP these resources belong to Terraform in the infra repo
    if "PUBSUB_EMULATOR_HOST" not in os.environ:
        raise SystemExit("PUBSUB_EMULATOR_HOST is not set; this script only targets the emulator")

    project = settings.google_cloud_project
    topic = pubsub_v1.PublisherClient.topic_path(project, settings.pubsub_landing_topic)
    subscription = pubsub_v1.SubscriberClient.subscription_path(
        project, settings.pubsub_landing_subscription
    )

    try:
        pubsub_v1.PublisherClient().create_topic(name=topic)
        print(f"Created {topic}")
    except AlreadyExists:
        print(f"Already exists: {topic}")

    with pubsub_v1.SubscriberClient() as subscriber:
        try:
            subscriber.create_subscription(
                name=subscription, topic=topic, ack_deadline_seconds=ACK_DEADLINE_SECONDS
            )
            print(f"Created {subscription}")
        except AlreadyExists:
            print(f"Already exists: {subscription}")

    try:
        storage.Client().create_bucket(settings.gcs_bucket)
        print(f"Created bucket {settings.gcs_bucket}")
    except Conflict:
        print(f"Already exists: bucket {settings.gcs_bucket}")


if __name__ == "__main__":
    main()
