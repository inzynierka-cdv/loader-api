from typing import Any

Record = dict[str, Any]


class ParseError(Exception):
    """The file cannot be read in the format its contract promises. Retrying will not help."""
