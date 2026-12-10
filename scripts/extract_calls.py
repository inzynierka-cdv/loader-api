"""Run one extraction by hand, without Pub/Sub: `python -m scripts.extract_calls --limit 5`.

Calls the real model: needs EXTRACT_ENABLED=true and Vertex AI credentials (ADC), and costs money.
"""

import argparse
import json

from app.handlers.extract_calls import extract_calls


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="calls to read (default: EXTRACT_BATCH_LIMIT)")
    parser.add_argument("--call", action="append", dest="calls", help="only this call number (repeatable)")
    args = parser.parse_args()
    print(json.dumps(extract_calls(limit=args.limit, only=args.calls), default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
