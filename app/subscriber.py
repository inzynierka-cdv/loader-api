import logging

from google.cloud import pubsub_v1
from google.cloud.pubsub_v1.subscriber.futures import StreamingPullFuture
from google.cloud.pubsub_v1.subscriber.message import Message
from google.cloud.pubsub_v1.types import FlowControl

from app.config import settings
from app.handlers.new_file import handle_message

logger = logging.getLogger(__name__)

MAX_MESSAGES = 2


def callback(message: Message) -> None:
    # Runs in a library thread; an exception left uncaught here would stop the whole subscriber
    try:
        handle_message(message)
    except Exception:
        logger.exception("Failed to process message %s", message.message_id)
        message.nack()
    else:
        message.ack()


def log_failure(future: StreamingPullFuture) -> None:
    if error := future.exception():
        logger.error("Subscriber stopped", exc_info=error)


def start_subscriber(client: pubsub_v1.SubscriberClient) -> StreamingPullFuture:
    subscription = client.subscription_path(
        settings.google_cloud_project, settings.pubsub_landing_subscription
    )
    future = client.subscribe(
        subscription,
        callback=callback,
        flow_control=FlowControl(max_messages=MAX_MESSAGES),
        await_callbacks_on_shutdown=True,
    )
    future.add_done_callback(log_failure)
    logger.info("Listening on %s", subscription)
    return future


def stop_subscriber(future: StreamingPullFuture) -> None:
    future.cancel()
    # Waits for the shutdown without raising; log_failure has already reported any failure
    future.exception()
