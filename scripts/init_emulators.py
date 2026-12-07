import os
from typing import Any

from google.api_core.exceptions import AlreadyExists, Conflict
from google.cloud import pubsub_v1, storage
from google.cloud.pubsub_v1.types import DeadLetterPolicy, RetryPolicy

from app.config import settings

ACK_DEADLINE_SECONDS = 600
# A poison message is acked off the main subscription after this many nacks
MAX_DELIVERY_ATTEMPTS = 5
# Pub/Sub's own default window: wide enough that a failing message does not return immediately
MIN_BACKOFF_SECONDS = 10
MAX_BACKOFF_SECONDS = 600
LANDING_DLQ_TOPIC = "landing-events-dlq"
LANDING_DLQ_SUBSCRIPTION = "loader-landing-dlq"


def landing_subscription_fields(project: str, topic_name: str, subscription_name: str) -> dict[str, Any]:
    """Pull subscription that backs off and then parks a message that never succeeds."""
    return {
        "name": pubsub_v1.SubscriberClient.subscription_path(project, subscription_name),
        "topic": pubsub_v1.PublisherClient.topic_path(project, topic_name),
        "ack_deadline_seconds": ACK_DEADLINE_SECONDS,
        "dead_letter_policy": DeadLetterPolicy(
            dead_letter_topic=pubsub_v1.PublisherClient.topic_path(project, LANDING_DLQ_TOPIC),
            max_delivery_attempts=MAX_DELIVERY_ATTEMPTS,
        ),
        "retry_policy": RetryPolicy(
            minimum_backoff={"seconds": MIN_BACKOFF_SECONDS},
            maximum_backoff={"seconds": MAX_BACKOFF_SECONDS},
        ),
    }


def ensure_topic_and_subscription(topic_name: str, subscription_name: str | None) -> None:
    project = settings.google_cloud_project
    topic = pubsub_v1.PublisherClient.topic_path(project, topic_name)
    try:
        pubsub_v1.PublisherClient().create_topic(name=topic)
        print(f"Created {topic}")
    except AlreadyExists:
        print(f"Already exists: {topic}")

    if not subscription_name:
        return
    subscription = pubsub_v1.SubscriberClient.subscription_path(project, subscription_name)
    with pubsub_v1.SubscriberClient() as subscriber:
        try:
            subscriber.create_subscription(
                name=subscription, topic=topic, ack_deadline_seconds=ACK_DEADLINE_SECONDS
            )
            print(f"Created {subscription}")
        except AlreadyExists:
            print(f"Already exists: {subscription}")


def ensure_landing_subscription(topic_name: str, subscription_name: str) -> None:
    """Create the landing subscription with a dead-letter policy, and refresh the policy if it already exists."""
    fields = landing_subscription_fields(settings.google_cloud_project, topic_name, subscription_name)
    with pubsub_v1.SubscriberClient() as subscriber:
        try:
            subscriber.create_subscription(request=fields)
            print(f"Created {fields['name']}")
        except AlreadyExists:
            print(f"Already exists: {fields['name']}")
        # A second init must not leave the subscription that was created before the policy existed
        subscriber.update_subscription(
            subscription={
                "name": fields["name"],
                "ack_deadline_seconds": fields["ack_deadline_seconds"],
                "dead_letter_policy": fields["dead_letter_policy"],
                "retry_policy": fields["retry_policy"],
            },
            update_mask={"paths": ["ack_deadline_seconds", "dead_letter_policy", "retry_policy"]},
        )
        confirmed = subscriber.get_subscription(subscription=fields["name"])
    print(
        f"Policy {confirmed.name}: attempts={confirmed.dead_letter_policy.max_delivery_attempts} "
        f"backoff={confirmed.retry_policy.minimum_backoff.seconds}-{confirmed.retry_policy.maximum_backoff.seconds}s "
        f"dead_letter={confirmed.dead_letter_policy.dead_letter_topic}"
    )


def main() -> None:
    # On GCP these resources belong to Terraform in the infra repo
    if "PUBSUB_EMULATOR_HOST" not in os.environ:
        raise SystemExit("PUBSUB_EMULATOR_HOST is not set; this script only targets the emulator")

    ensure_topic_and_subscription(settings.pubsub_landing_topic, None)
    # The dead-letter topic needs its own subscription, or a parked message is discarded
    ensure_topic_and_subscription(LANDING_DLQ_TOPIC, LANDING_DLQ_SUBSCRIPTION)
    ensure_landing_subscription(settings.pubsub_landing_topic, settings.pubsub_landing_subscription)
    ensure_topic_and_subscription(settings.pubsub_commands_topic, settings.pubsub_commands_subscription)

    try:
        storage.Client().create_bucket(settings.gcs_bucket)
        print(f"Created bucket {settings.gcs_bucket}")
    except Conflict:
        print(f"Already exists: bucket {settings.gcs_bucket}")


if __name__ == "__main__":
    main()
