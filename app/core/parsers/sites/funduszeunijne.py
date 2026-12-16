"""funduszeunijne.gov.pl: the funds portal's own call pages, one for every call the portal lists.

One template for every programme (28 pages of 9 programmes checked in December 2026):
* section.content-header: .infoHeader (programme, action) and h1, the title, often with the call's number;
* section.box.info div.bordered: div.headline with the status (span.title) and the application window
  (span.dateFrom "od dd.mm.yyyy", span.dateTo "do dd.mm.yyyy"), then the institution's own paragraphs;
* #mainText div.textBlock: h3 sections under fixed names, each running to the next heading.

What stands under a heading is the institution's free text, so it is kept as text; only its plainest forms
become values (one amount in złoty, one percentage, one call number). Anything less plain stays text.
"""

import copy
import re
from collections.abc import Iterator
from datetime import date
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag

from app.core.parsers.readable import inline, page_text
from app.core.parsers.sites.base import Document, SitePage
from app.core.parsers.sites.text import (
    FILE_TYPES,
    OUTDATED,
    absolute,
    amounts,
    call_codes,
    in_force,
    only,
    percentages,
    selection_mode,
)

# h3 as the site prints it -> the fact its text is
TEXT_SECTIONS = {
    "Kto może składać wnioski?": "who_may_apply",
    "Na co można otrzymać dofinansowanie/wsparcie?": "what_for",
    "Poziom dofinansowania projektu/przedsięwzięcia": "funding_level",
    "Jaka jest pula środków na nabór wniosków?": "budget",
}
# h3 as the site prints it -> what the links under it are
DOCUMENT_SECTIONS = {
    "Regulamin naboru": "regulation",
    "Kryteria wyboru projektów/przedsięwzięć": "criteria",
    "Wzór wniosku o dofinansowanie/o objęcie wsparciem": "application_form",
    "Wzór umowy o dofinansowanie/o objęcie wsparciem": "agreement",
    "Linki": "links",
}
WINDOW = {"opens_at": ("span.dateFrom", "od"), "closes_at": ("span.dateTo", "do")}
FILE_DETAILS = re.compile(r"\(\s*([a-z0-9]{2,4})\s+[\d.,]+\s*[kmg]?b\s*\)", re.IGNORECASE)


def read(soup: BeautifulSoup, url: str) -> SitePage:
    page = SitePage()
    header = soup.select_one("section.content-header")
    heading = header.find("h1") if header else None
    box = soup.select_one("section.box.info div.bordered")
    headline = box.select_one("div.headline") if box else None
    # The institution's paragraphs under the headline: the call's number and mode, among other things
    stated = [inline(heading)] if heading else []
    stated += [inline(paragraph) for paragraph in box.find_all("p", recursive=False)] if box else []
    sections = list(_sections(soup))
    texts = {TEXT_SECTIONS[name]: page_text(body) for name, body in reversed(sections) if name in TEXT_SECTIONS}

    page.fact("call_code", only(code for text in stated for code in call_codes(text)))
    if headline:
        status = headline.select_one("span.title")
        page.fact("status", inline(status) if status else None)
        for name, (selector, word) in WINDOW.items():
            found = headline.select_one(selector)
            page.fact(name, _day(inline(found), word) if found else None)
    page.fact("selection_mode", selection_mode([*stated, texts.get("who_may_apply", "")]))
    for field in TEXT_SECTIONS.values():
        text = texts.get(field)
        if field == "budget" and text:
            text = in_force(text)
        page.fact(field, text)
        if field == "funding_level" and text:
            page.fact("max_funding_pct", only(percentages(text)))
        if field == "budget" and text:
            page.fact("budget_pln", only(amounts(text)))
    for name, body in sections:
        if name in DOCUMENT_SECTIONS:
            for document in _documents(body, DOCUMENT_SECTIONS[name], url):
                page.document(document)
    return page


def _sections(soup: BeautifulSoup) -> Iterator[tuple[str, Tag]]:
    """(heading, a detached copy of what follows it up to the next heading); the page's tree stays as it was."""
    for heading in soup.select("#mainText div.textBlock h3"):
        body = soup.new_tag("div")
        for node in heading.next_siblings:
            if isinstance(node, Tag) and node.name in ("h2", "h3"):
                break
            body.append(copy.copy(node))
        yield inline(heading), body


def _day(text: str, word: str) -> str | None:
    found = re.fullmatch(rf"{word}\s+(\d{{2}})\.(\d{{2}})\.(\d{{4}})", text)
    if not found:
        return None
    try:
        return date(int(found[3]), int(found[2]), int(found[1])).isoformat()
    except ValueError:
        return None


def _documents(body: Tag, section: str, base_url: str) -> Iterator[Document]:
    current = True
    for node in body.descendants:
        if isinstance(node, NavigableString):
            if OUTDATED.search(node) and node.find_parent("a") is None:
                current = False
            continue
        if not isinstance(node, Tag) or node.name != "a" or not node.get("href"):
            continue
        url = absolute(str(node["href"]), base_url)
        if url:
            yield Document(url, inline(node) or None, section, _file_type(url, node), current)


def _file_type(url: str, link: Tag) -> str | None:
    suffix = PurePosixPath(urlsplit(url).path).suffix.lower().lstrip(".")
    if suffix in FILE_TYPES:
        return suffix
    # The site writes the type next to the link: <span class="file-details"> (PDF 460 KB)</span>
    following = link.find_next_sibling()
    if following is not None and "file-details" in (following.get("class") or []):
        found = FILE_DETAILS.search(following.get_text(" "))
        if found and found.group(1).lower() in FILE_TYPES:
            return found.group(1).lower()
    return None
