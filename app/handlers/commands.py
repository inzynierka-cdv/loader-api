import json
import logging
from collections.abc import Callable

from google.cloud.pubsub_v1.subscriber.message import Message

from app.handlers import extract_calls, refresh_marts

logger = logging.getLogger(__name__)

# Looked up when the command arrives, not bound at import, so a test can replace one handler
COMMANDS: dict[str, Callable[[], object]] = {
    "refresh_marts": lambda: refresh_marts.refresh_marts(),
    "extract_calls": lambda: extract_calls.extract_calls(),
}


def handle_command(message: Message) -> None:
    """A scheduler message such as `{"cmd": "refresh_marts"}`. Unknown commands are logged and dropped."""
    try:
        command = json.loads(message.data).get("cmd")
    except (ValueError, AttributeError):
        command = None
    handler = COMMANDS.get(command) if isinstance(command, str) else None
    if handler is None:
        logger.warning("Ignoring command message %s: %r", message.message_id, message.data[:200])
        return
    handler()
