"""Readable text of an HTML element, shared by the generic page reader and the readers of single sites."""

import re

from bs4 import Comment, Doctype, NavigableString, ProcessingInstruction, Tag

# A paragraph is set off by a blank line, a line element starts a new line, the rest flows inline
_PARAGRAPHS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "dl", "table", "blockquote", "pre"}
_LINES = {"li", "tr", "dt", "dd", "div", "section", "article", "main", "figcaption", "address", "caption"}
_CELLS = {"td", "th"}
# Private-use markers: real whitespace is collapsed first, then markers become the line breaks
_LINE, _PARAGRAPH = "", ""
_AROUND_MARKER = re.compile(f" *([{_LINE}{_PARAGRAPH}]) *")
_MARKERS = re.compile(f"[{_LINE}{_PARAGRAPH}]+")
_WHITESPACE = re.compile(r"\s+")
_BLANK_RUNS = re.compile(r"\n{3,}")


def inline(element: Tag) -> str:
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
