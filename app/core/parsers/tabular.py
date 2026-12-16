import csv
import io
import re
from collections.abc import Iterator
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from app.core.contracts import Contract, ParserLayout
from app.core.parsers.base import ParseError, Record
from app.core.parsers.layouts import is_empty, match_layout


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
            header_row = 0
            rows = sheet.iter_rows(values_only=True)
            for number, row in enumerate(rows, start=1):
                if number > spec.header_search_rows:
                    break
                found = match_layout(list(row), spec.layouts)
                if found:
                    header_row = number
                    break
            if not found:
                continue
            matched_sheets += 1
            layout, positions = found
            for number, row in enumerate(rows, start=header_row + 1):
                record = _record(layout, positions, row)
                if record is None:
                    continue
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
