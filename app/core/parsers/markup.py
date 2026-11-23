from collections.abc import Iterator
from typing import Any

from bs4 import BeautifulSoup, Tag

from app.core.contracts import Contract
from app.core.parsers.base import ParseError, Record
from app.core.parsers.layouts import is_empty, match_layout


def _soup(content: bytes) -> BeautifulSoup:
    try:
        return BeautifulSoup(content, "lxml")
    except Exception as error:  # bs4 raises several unrelated types on broken input
        raise ParseError(f"Not readable HTML: {error}") from error


def _read(element: Tag, attr: str | None) -> str | None:
    if attr:
        value = element.get(attr)
        return value if isinstance(value, str) else None
    return element.get_text(" ", strip=True)


def parse_html(contract: Contract, content: bytes) -> Iterator[Record]:
    spec = contract.parser
    soup = _soup(content)
    if spec.items:
        yield from _items(contract, soup)
    elif spec.tables:
        yield from _tables(contract, soup)
    else:
        raise ParseError("The contract has neither parser.items nor parser.tables for html")


def _items(contract: Contract, soup: BeautifulSoup) -> Iterator[Record]:
    spec = contract.parser
    for position, item in enumerate(soup.select(spec.items or ""), start=1):
        record: dict[str, Any] = {"_item": position}
        for name, field in spec.fields.items():
            targets = item.select(field.select) if field.select else [item]
            values = [value for target in targets if (value := _read(target, field.attr)) is not None]
            record[name] = values if field.all else (values[0] if values else None)
        yield record


def _tables(contract: Contract, soup: BeautifulSoup) -> Iterator[Record]:
    spec = contract.parser
    if not spec.layouts:
        raise ParseError("The contract has no parser.layouts for html tables")
    title = soup.title.get_text(" ", strip=True) if soup.title else None
    matched = 0
    for table_number, table in enumerate(soup.select(spec.tables or "table"), start=1):
        layout, positions, group = None, {}, None
        for row_number, row in enumerate(table.find_all("tr"), start=1):
            cells = row.find_all(["th", "td"])
            texts = [cell.get_text(" ", strip=True) for cell in cells]
            if layout is None:
                found = match_layout(texts, spec.layouts)
                if found:
                    layout, positions = found
                    matched += 1
                continue
            filled = [text for text in texts if not is_empty(text)]
            if not filled:
                continue
            if len(filled) < layout.min_cells:
                group = filled[-1]
                continue
            record: dict[str, Any] = {
                column: texts[index] if index < len(texts) else None for column, index in positions.items()
            }
            if all(is_empty(record.get(column)) for column in layout.required):
                continue
            link = row.find("a", href=True)
            yield {
                "_table": table_number,
                "_row": row_number,
                "_layout": layout.name,
                "_page_title": title,
                "link": link["href"] if link else None,
                **({layout.group_column: group} if layout.group_column else {}),
                **layout.constants,
                **record,
            }
    if matched == 0:
        raise ParseError("No table matches any of the contract layouts")
