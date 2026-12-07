from scripts.init_emulators import (
    ACK_DEADLINE_SECONDS,
    LANDING_DLQ_TOPIC,
    MAX_BACKOFF_SECONDS,
    MAX_DELIVERY_ATTEMPTS,
    MIN_BACKOFF_SECONDS,
    landing_subscription_fields,
)


def test_landing_subscription_retries_then_dead_letters() -> None:
    fields = landing_subscription_fields("local", "landing-events", "loader-landing")

    assert fields["name"].endswith("/subscriptions/loader-landing")
    assert fields["topic"].endswith("/topics/landing-events")
    assert fields["ack_deadline_seconds"] == ACK_DEADLINE_SECONDS
    assert fields["dead_letter_policy"].max_delivery_attempts == MAX_DELIVERY_ATTEMPTS
    assert fields["dead_letter_policy"].dead_letter_topic.endswith(f"/topics/{LANDING_DLQ_TOPIC}")
    assert fields["retry_policy"].minimum_backoff.seconds == MIN_BACKOFF_SECONDS
    assert fields["retry_policy"].maximum_backoff.seconds == MAX_BACKOFF_SECONDS
