import json

from app.core.registry import register_sources
from app.handlers.refresh_marts import refresh_marts


def main() -> None:
    register_sources()
    print(json.dumps(refresh_marts(), default=str))


if __name__ == "__main__":
    main()
