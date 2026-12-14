"""Parsers turn the bytes of a landed file into records, one dict per record.

The contract picks the parser through `format`. Parsers keep the values as the source wrote them: renaming
columns to the contract's canonical names is structure, but fixing a value is the job of `app.core.cleaning`.

`url` is where ingest fetched the file (`source_url` in its metadata). Only a reader whose site decides how to read
the file uses it (a call page: see app/core/parsers/sites/).
"""

from collections.abc import Callable, Iterator

from app.core.contracts import Contract
from app.core.parsers.base import ParseError, Record
from app.core.parsers.documents import parse_json, parse_jsonl
from app.core.parsers.markup import parse_html
from app.core.parsers.office import parse_document
from app.core.parsers.tabular import parse_csv, parse_xlsx

PARSERS: dict[str, Callable[[Contract, bytes, str | None], Iterator[Record]]] = {
    "json": parse_json,
    "jsonl": parse_jsonl,
    "xlsx": parse_xlsx,
    "html": parse_html,
    "csv": parse_csv,
    "document": parse_document,
}


def parse_records(contract: Contract, content: bytes, url: str | None = None) -> list[Record]:
    return list(PARSERS[contract.format](contract, content, url))


__all__ = ["PARSERS", "ParseError", "Record", "parse_records"]
