"""www.gov.pl: call pages of institutions on the government portal (NFOŚiGW above all, its FENX calls among them).

The portal gives every institution one article template, and the institution writes the rest as free text
(25 pages of NFOŚiGW and the Modernisation Fund checked in December 2026):
* article.article-area__article: h2, the title, often with the call's number and "tryb niekonkurencyjny";
* sections that start with a paragraph or a list item holding nothing but bold text, the section's name
  ("Beneficjenci", "Kto może składać wnioski?", "Alokacja"), or opening with bold text that ends in a colon
  ("Przedmiot naboru: Przedmiotem naboru jest ..."), each running to the next such name or heading. A bold line
  "name: value" is a section of one line. The names vary between pages, so only the ones listed below become
  facts; any other name only ends the section before it;
* FENX calls state the application window in fixed sentences ("Termin, od którego można składać wnioski: ...");
* h3 "Materiały": the attached files, a.file-download, whose aria-label gives the file's format.

What a link is for the page does not say ("Materiały" lists regulations, programmes, forms and notices
alike), so its documents come under the section "materials" and silver.document_role reads their role from
the title (migration 024).

No field is required of these pages in ops.v_parser_drift: a programme of NFOŚiGW's own has no number nor window,
and a news item about a call (also under www.gov.pl) has no sections at all, so a missing field is no sign of a
changed template. A changed template shows as the reader finding nothing on the FENX pages, which always have
a number.
"""

import re
from collections.abc import Iterator
from datetime import date

from bs4 import BeautifulSoup, NavigableString, Tag

from app.core.parsers.readable import inline
from app.core.parsers.sites.base import Document, SitePage
from app.core.parsers.sites.text import (
    FILE_TYPES,
    absolute,
    amounts,
    call_codes,
    in_force,
    only,
    percentages,
    selection_mode,
)

# A section's name as the pages print it, from its start (case and a final colon ignored) -> the fact its text is
TEXT_SECTIONS = (
    (re.compile(r"^(kto może (składać wnioski|się ubiegać)|beneficjenci|beneficjentami programu|"
                r"rodzaj podmiotów, które mogą)"),
     "who_may_apply"),
    (re.compile(r"^(na co można otrzymać dofinansowanie|nabór wniosków o dofinansowanie dotyczy następujących "
                r"rodzajów przedsięwzięć|rodzaje przedsięwzięć podlegających|typ projektów podlegających|"
                r"przedmiot naboru)"),
     "what_for"),
    (re.compile(r"^(intensywność dofinansowania|maksymalny udział dofinansowania|maksymalny dopuszczalny poziom "
                r"dofinansowania)"),
     "funding_level"),
    (re.compile(r"^(alokacja|budżet naboru|ogólna pula środków|kwota środków przeznaczona na dofinansowanie)"),
     "budget"),
)
# Blocks of text; a block's own text leaves out the blocks inside it, which come on their own
BLOCKS = ("h2", "h3", "h4", "p", "li", "td", "th")
NESTED = {"h2", "h3", "h4", "p", "li", "ul", "ol", "table", "div"}
# A bold line longer than this is a stressed sentence, not a section's name
MAX_NAME = 300
# The FE call announcement's fixed sentences on the application window
WINDOW = {
    "opens_at": re.compile(r"^termin,? od którego można składać wnioski:?\s*(\d{2})\.(\d{2})\.(\d{4})", re.I),
    "closes_at": re.compile(r"^termin,? do którego można składać wnioski:?\s*(\d{2})\.(\d{2})\.(\d{4})", re.I),
}
CALL_NUMBER_LINE = re.compile(r"^(nabór nr|numer naboru|tryb wyboru)", re.IGNORECASE)
FORMAT = re.compile(r"format:\s*([a-z0-9]{2,4})\b", re.IGNORECASE)


def read(soup: BeautifulSoup, url: str) -> SitePage:
    page = SitePage()
    article = soup.select_one("article.article-area__article")
    if article is None:
        return page
    title = article.find("h2")
    blocks = list(_blocks(article))
    sections = list(_sections(blocks))
    lines = [text for _, text in blocks]
    texts: dict[str, str] = {}
    for name, body in sections:
        field = _field(name)
        if field and field not in texts and body:
            texts[field] = body

    stated = [inline(title)] if title else []
    stated += [text for text in lines if CALL_NUMBER_LINE.match(text)]
    page.fact("call_code", only(code for text in stated for code in call_codes(text)))
    page.fact("selection_mode", selection_mode([*stated, texts.get("who_may_apply", "")]))
    for field, pattern in WINDOW.items():
        page.fact(field, only(day for text in lines if (day := _day(pattern.match(text)))))
    for field in ("who_may_apply", "what_for", "funding_level", "budget"):
        text = texts.get(field)
        if field == "budget" and text:
            text = in_force(text)
        page.fact(field, text)
        if field == "funding_level" and text:
            page.fact("max_funding_pct", only(percentages(text)))
        if field == "budget" and text:
            page.fact("budget_pln", only(amounts(text)))
    for link in article.select("a.file-download[href]"):
        document = _document(link, url)
        if document:
            page.document(document)
    return page


def _blocks(article: Tag) -> Iterator[tuple[str | None, str]]:
    """(the section's name the block opens, or None; the block's own text), in the page's order."""
    for block in article.find_all(BLOCKS):
        if block.find_parent("a") is not None:
            continue
        own = _own(block)
        text = _clean(" ".join(own))
        if not text:
            continue
        if block.name in ("h2", "h3", "h4"):
            yield text, text
            continue
        yield _name(own, text), text


def _name(own: list[NavigableString], text: str) -> str | None:
    """The name a block opens a section with: all of it in bold, or its bold start when that ends in a colon."""
    lead = []
    for node in own:
        if not node.strip():
            continue
        if node.find_parent(["strong", "b"]) is None:
            break
        lead.append(node)
    bold = _clean(" ".join(lead))
    if not bold or len(bold) > MAX_NAME:
        return None
    if bold == text:
        name = bold.split(":", 1)[0] if ":" in bold.rstrip(":") else bold
        return name if len(name) <= MAX_NAME else None
    if bold.endswith(":") and text.startswith(bold) and len(bold) <= MAX_NAME:
        return bold
    return None


def _clean(text: str) -> str:
    """Whitespace made single; the zero-width spaces the portal puts before underscores dropped."""
    return " ".join(text.replace("\u200b", "").split())


def _own(block: Tag) -> list[NavigableString]:
    """The block's text nodes that no nested block holds."""
    found = []
    for node in block.descendants:
        if not isinstance(node, NavigableString) or type(node) is not NavigableString:
            continue
        holder = node.parent
        nested = False
        while holder is not None and holder is not block:
            if holder.name in NESTED:
                nested = True
                break
            holder = holder.parent
        if not nested:
            found.append(node)
    return found


def _sections(blocks: list[tuple[str | None, str]]) -> Iterator[tuple[str, str]]:
    """(section's name, its text up to the next name); a block that opens a section brings what follows its name."""
    name, body = None, []
    for opens, text in blocks:
        if opens is not None:
            if name is not None:
                yield name, "\n".join(body)
            rest = text[len(opens):].lstrip(" :") if text.startswith(opens) else ""
            name, body = opens, [rest] if rest else []
        elif name is not None:
            body.append(text)
    if name is not None:
        yield name, "\n".join(body)


def _field(name: str) -> str | None:
    key = name.lower().rstrip(":").strip()
    return next((field for pattern, field in TEXT_SECTIONS if pattern.match(key)), None)


def _day(found: re.Match[str] | None) -> str | None:
    if not found:
        return None
    try:
        return date(int(found[3]), int(found[2]), int(found[1])).isoformat()
    except ValueError:
        return None


def _document(link: Tag, base_url: str) -> Document | None:
    url = absolute(str(link["href"]), base_url)
    if not url:
        return None
    # The title is the link's first line; the file's name and size follow in spans
    title = next((text.strip() for text in link.find_all(string=True, recursive=False) if text.strip()), None)
    found = FORMAT.search(str(link.get("aria-label") or ""))
    file_type = found.group(1).lower() if found and found.group(1).lower() in FILE_TYPES else None
    return Document(url, _clean(title) or None if title else None, "materials", file_type)
