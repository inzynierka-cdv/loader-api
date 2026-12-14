import json
from collections.abc import Iterator
from typing import Any

from jsonpath_ng.ext import parse as parse_jsonpath

from app.core.contracts import Contract
from app.core.parsers.base import ParseError, Record


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ParseError(f"Not UTF-8 text: {error}") from error


def parse_json(contract: Contract, content: bytes, url: str | None = None) -> Iterator[Record]:
    try:
        document = json.loads(_decode(content))
    except ValueError as error:
        raise ParseError(f"Invalid JSON: {error}") from error
    path = contract.parser.records_path
    if path:
        items: list[Any] = [match.value for match in parse_jsonpath(path).find(document)]
    elif isinstance(document, list):
        items = document
    else:
        items = [document]
    for item in items:
        if not isinstance(item, dict):
            raise ParseError(f"Record is {type(item).__name__}, expected an object")
        yield item


def parse_jsonl(contract: Contract, content: bytes, url: str | None = None) -> Iterator[Record]:
    for number, line in enumerate(_decode(content).splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as error:
            raise ParseError(f"Invalid JSON on line {number}: {error}") from error
        if not isinstance(item, dict):
            raise ParseError(f"Line {number} is {type(item).__name__}, expected an object")
        yield item
