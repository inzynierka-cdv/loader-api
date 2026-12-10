"""Publish a command for the loader, the way Cloud Scheduler does: `python -m scripts.send_command refresh_marts`."""

import argparse
import json

from google.cloud import pubsub_v1

from app.config import settings
from app.handlers.commands import COMMANDS


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cmd", choices=sorted(COMMANDS))
    args = parser.parse_args()

    publisher = pubsub_v1.PublisherClient()
    topic = publisher.topic_path(settings.google_cloud_project, settings.pubsub_commands_topic)
    message_id = publisher.publish(topic, json.dumps({"cmd": args.cmd}).encode()).result()
    print(f"Published {args.cmd} to {topic} as {message_id}")


if __name__ == "__main__":
    main()
