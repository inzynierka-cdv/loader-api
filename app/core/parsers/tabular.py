import csv
import io
import logging
import re
from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from zipfile import BadZipFile

from lxml.etree import iterparse
from openpyxl import load_workbook
from openpyxl.packaging.relationship import get_dependents, get_rels_path
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.xml.constants import REL_NS, SHEET_MAIN_NS

from app.core.cleaning import url as clean_url
from app.core.contracts import Contract, ParserLayout
from app.core.parsers.base import ParseError, Record
from app.core.parsers.layouts import is_empty, match_layout

logger = logging.getLogger(__name__)


def _links(sheet: Any, column: int) -> dict[int, str]:
    """Read-only openpyxl omits hyperlinks. Stream just the references in the mapped column."""
    path = sheet._worksheet_path
    archive = sheet.parent._archive
    try:
        relationships = get_dependents(archive, get_rels_path(path))
    except KeyError:
        return {}
    targets = {
        rel.Id: rel.Target for rel in relationships
        if rel.Type.endswith("/hyperlink") and rel.TargetMode == "External"
    }
    if not targets:
        return {}
    single_cell = re.compile(get_column_letter(column + 1) + r"([1-9]\d*)")
    result = {}
    with archive.open(path) as xml:
        for _, node in iterparse(xml, events=("end",), resolve_entities=False, no_network=True):
            if node.tag == f"{{{SHEET_MAIN_NS}}}hyperlink":
                ref = single_cell.fullmatch(node.get("ref", ""))
                target = targets.get(node.get(f"{{{REL_NS}}}id"))
                if ref and target:
                    try:
                        link = clean_url(target)
                    except ValueError:
                        link = None
                    if link:
                        result[int(ref[1])] = link
            node.clear()
            while node.getprevious() is not None:
                del node.getparent()[0]
    return result


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _record(layout: ParserLayout, positions: dict[str, int], row: tuple[Any, ...]) -> Record | None:
    values = {column: _json_safe(row[index]) if index < len(row) else None for column, index in positions.items()}
    if all(is_empty(values.get(column)) for column in layout.required):
        return None
    for column, pattern in layout.skip_if.items():
        cell = values.get(column)
        if isinstance(cell, str) and re.fullmatch(pattern, cell.strip(), re.IGNORECASE):
            return None
    return values


def parse_xlsx(contract: Contract, content: bytes, url: str | None = None) -> Iterator[Record]:
    spec = contract.parser
    if not spec.layouts:
        raise ParseError("The contract has no parser.layouts for xlsx")
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (InvalidFileException, BadZipFile, OSError, KeyError, ValueError) as error:
        raise ParseError(f"Not a readable XLSX file: {error}") from error
    matched_sheets = 0
    try:
        for sheet in workbook.worksheets:
            if any(re.fullmatch(pattern, sheet.title) for pattern in spec.sheets_exclude):
                continue
            found = None
            nonempty = False
            header_row = 0
            rows = sheet.iter_rows(values_only=True)
            for number, row in enumerate(rows, start=1):
                nonempty |= any(not is_empty(cell) for cell in row)
                if number > spec.header_search_rows:
                    break
                found = match_layout(list(row), spec.layouts)
                if found:
                    header_row = number
                    break
            if not found:
                if nonempty or any(not is_empty(cell) for row in rows for cell in row):
                    logger.warning("Unknown XLSX header in %s sheet %r", contract.source, sheet.title)
                continue
            matched_sheets += 1
            layout, positions = found
            links = _links(sheet, positions["link"]) if "link" in positions else {}
            counts = Counter(links.values())
            for number, row in enumerate(rows, start=header_row + 1):
                record = _record(layout, positions, row)
                if record is None:
                    continue
                if target := links.get(number):
                    # A shared project page (e.g. Innostart) cannot identify an individual round.
                    record["_link_target"] = target
                    if counts[target] == 1 and not clean_url(record.get("link")):
                        record["_link_label"], record["link"] = record.get("link"), target
                extra = {layout.sheet_column: sheet.title} if layout.sheet_column else {}
                yield {
                    "_sheet": sheet.title,
                    "_row": number,
                    "_layout": layout.name,
                    **layout.constants,
                    **extra,
                    **record,
                }
    finally:
        workbook.close()
    if matched_sheets == 0:
        raise ParseError("No worksheet matches any of the contract layouts")


def parse_csv(contract: Contract, content: bytes, url: str | None = None) -> Iterator[Record]:
    spec = contract.parser
    try:
        text = content.decode(spec.encoding)
    except UnicodeDecodeError as error:
        raise ParseError(f"Not {spec.encoding} text: {error}") from error
    reader = csv.reader(io.StringIO(text), delimiter=spec.delimiter)
    try:
        if spec.layouts:
            yield from _csv_with_layouts(contract, reader)
        else:
            header = next(reader, None)
            if not header:
                raise ParseError("The CSV file is empty")
            names = [cell.strip() for cell in header]
            for number, row in enumerate(reader, start=2):
                if any(not is_empty(cell) for cell in row):
                    yield {"_row": number, **dict(zip(names, row, strict=False))}
    except csv.Error as error:
        raise ParseError(f"Invalid CSV: {error}") from error


def _csv_with_layouts(contract: Contract, reader: Any) -> Iterator[Record]:
    layout, positions = None, {}
    for number, row in enumerate(reader, start=1):
        if layout is None:
            found = match_layout(row, contract.parser.layouts)
            if found:
                layout, positions = found
            elif number >= contract.parser.header_search_rows:
                raise ParseError("No header row matches any of the contract layouts")
            continue
        record = _record(layout, positions, tuple(row))
        if record is not None:
            yield {"_row": number, "_layout": layout.name, **layout.constants, **record}
    if layout is None:
        raise ParseError("No header row matches any of the contract layouts")
