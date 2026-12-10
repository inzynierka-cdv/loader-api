import re
from collections.abc import Iterator
from typing import Any

from bs4 import BeautifulSoup, Comment, Doctype, NavigableString, ProcessingInstruction, Tag, UnicodeDammit

from app.core.contracts import Contract, HtmlPage
from app.core.parsers.base import ParseError, Record
from app.core.parsers.layouts import is_empty, match_layout


def _soup(content: bytes) -> BeautifulSoup:
    # A declared charset wins; without one, valid UTF-8 beats a statistical guess (which reads Polish as EUC-KR)
    decoded = UnicodeDammit(content, is_html=True, user_encodings=["utf-8"]).unicode_markup
    try:
        return BeautifulSoup(decoded if decoded is not None else content, "lxml")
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
    elif spec.page:
        yield _page(spec.page, soup)
    else:
        raise ParseError("The contract has neither parser.items, parser.tables nor parser.page for html")


def _items(contract: Contract, soup: BeautifulSoup) -> Iterator[Record]:
    spec = contract.parser
    for position, item in enumerate(soup.select(spec.items or ""), start=1):
        record: dict[str, Any] = {"_item": position}
        for name, field in spec.fields.items():
            targets = item.select(field.select) if field.select else [item]
            values = [value for target in targets if (value := _read(target, field.attr)) is not None]
            record[name] = values if field.all else (values[0] if values else None)
        yield record


# A paragraph is set off by a blank line, a line element starts a new line, the rest flows inline
_PARAGRAPHS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "dl", "table", "blockquote", "pre"}
_LINES = {"li", "tr", "dt", "dd", "div", "section", "article", "main", "figcaption", "address", "caption"}
_CELLS = {"td", "th"}
# Private-use markers: real whitespace is collapsed first, then markers become the line breaks
_LINE, _PARAGRAPH = "\ue000", "\ue001"
_AROUND_MARKER = re.compile(f" *([{_LINE}{_PARAGRAPH}]) *")
_MARKERS = re.compile(f"[{_LINE}{_PARAGRAPH}]+")
_WHITESPACE = re.compile(r"\s+")
_BLANK_RUNS = re.compile(r"\n{3,}")


def _page(spec: HtmlPage, soup: BeautifulSoup) -> Record:
    for selector in spec.drop:
        for element in soup.select(selector):
            element.decompose()
    candidates = [element for selector in spec.content for element in soup.select(selector)]
    best = max(candidates, key=lambda element: len(element.get_text(strip=True)), default=None)
    if best is None or len(best.get_text(strip=True)) < spec.min_chars:
        best = soup.body or soup
    # The call's own heading sits in the content; an h1 elsewhere is often the site's logo
    heading = best.find("h1") or soup.find("h1")
    title = _inline(heading) if heading else None
    if not title and soup.title:
        title = _inline(soup.title)
    text = page_text(best)
    if not text:
        raise ParseError("The page has no readable text")
    if len(text) > spec.max_chars:
        text = text[: spec.max_chars].rsplit("\n", 1)[0].rstrip()
    return {"title": title or None, "text": text}


def _inline(element: Tag) -> str:
    return _WHITESPACE.sub(" ", element.get_text(" ")).strip()


def page_text(root: Tag) -> str:
    """Readable text: paragraphs apart, list items and table rows on their own lines, cells split by |.

    Line breaks in the HTML source are only formatting, so all whitespace collapses to spaces and the
    structure alone decides where lines end.
    """
    parts: list[str] = []
    _walk(root, parts)
    text = _AROUND_MARKER.sub(r"\1", _WHITESPACE.sub(" ", "".join(parts)))
    text = _MARKERS.sub(lambda run: "\n\n" if _PARAGRAPH in run.group() else "\n", text)
    lines = (line.strip().removesuffix(" |").strip() for line in text.split("\n"))
    # A list item holding only an icon or a link to a dropped element leaves a bare bullet
    text = "\n".join(line for line in lines if line != "•")
    return _BLANK_RUNS.sub("\n\n", text).strip()


def _walk(node: Tag, parts: list[str]) -> None:
    for child in node.children:
        if isinstance(child, NavigableString):
            if not isinstance(child, Comment | Doctype | ProcessingInstruction):
                parts.append(str(child))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name
        if name == "br":
            parts.append(_LINE)
        elif name in _PARAGRAPHS:
            parts.append(_PARAGRAPH)
            _walk(child, parts)
            parts.append(_PARAGRAPH)
        elif name in _LINES:
            parts.append(_LINE + ("• " if name == "li" else ""))
            _walk(child, parts)
            parts.append(_LINE)
        elif name in _CELLS:
            _walk(child, parts)
            parts.append(" | ")
        else:
            _walk(child, parts)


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
