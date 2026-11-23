import logging
from collections.abc import Callable

from google.cloud import pubsub_v1
from google.cloud.pubsub_v1.subscriber.futures import StreamingPullFuture
from google.cloud.pubsub_v1.subscriber.message import Message
from google.cloud.pubsub_v1.types import FlowControl

from app.config import settings
from app.handlers.new_file import handle_message
from app.handlers.refresh_marts import handle_command

logger = logging.getLogger(__name__)

MAX_MESSAGES = 2

type Handler = Callable[[Message], None]


def make_callback(handler: Handler) -> Callable[[Message], None]:
    def callback(message: Message) -> None:
        # Runs in a library thread; an exception left uncaught here would stop the whole subscriber
        try:
            handler(message)
        except Exception:
            logger.exception("Failed to process message %s", message.message_id)
            message.nack()
        else:
            message.ack()

    return callback


def log_failure(future: StreamingPullFuture) -> None:
    if error := future.exception():
        logger.error("Subscriber stopped", exc_info=error)


def _subscribe(client: pubsub_v1.SubscriberClient, name: str, handler: Handler) -> StreamingPullFuture:
    subscription = client.subscription_path(settings.google_cloud_project, name)
    future = client.subscribe(
        subscription,
        callback=make_callback(handler),
        flow_control=FlowControl(max_messages=MAX_MESSAGES),
        await_callbacks_on_shutdown=True,
    )
    future.add_done_callback(log_failure)
    logger.info("Listening on %s", subscription)
    return future


def start_subscribers(client: pubsub_v1.SubscriberClient) -> list[StreamingPullFuture]:
    """New landing files and, when configured, commands such as a mart refresh."""
    futures = [_subscribe(client, settings.pubsub_landing_subscription, handle_message)]
    if settings.pubsub_commands_subscription:
        futures.append(_subscribe(client, settings.pubsub_commands_subscription, handle_command))
    return futures


def stop_subscribers(futures: list[StreamingPullFuture]) -> None:
    for future in futures:
        future.cancel()
    for future in futures:
        # Waits for the shutdown without raising; log_failure has already reported any failure
        future.exception()
