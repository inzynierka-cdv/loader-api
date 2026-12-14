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
from collections.abc import Iterable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import PurePosixPath
from urllib.parse import quote, urljoin, urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag

from app.core.cleaning import CALL_CODE, call_code
from app.core.parsers.readable import inline, page_text
from app.core.parsers.sites.base import Document, SitePage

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
# What a section lists after one of these is no longer in force ("Nieaktualne:", "Wersje archiwalne:")
OUTDATED = re.compile(r"nieaktualn|archiwaln", re.IGNORECASE)
WINDOW = {"opens_at": ("span.dateFrom", "od"), "closes_at": ("span.dateTo", "do")}
NON_COMPETITIVE = re.compile(r"niekonkurencyjn|pozakonkursow", re.IGNORECASE)
COMPETITIVE = re.compile(r"(?<!nie)konkurencyjn", re.IGNORECASE)
# 47 420 119 PLN, 8 626 000,00 zł, 5 mln zł; the currency right after the number (słownie: ... złotych is not one)
AMOUNT = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ .  ]\d{3})+|\d+)(?:,(\d{1,2}))?\s*(mld|mln|tys\.?)?\s*(?:zł|pln|złotych)"
    r"(?![a-ząćęłńóśźż])",
    re.IGNORECASE,
)
MULTIPLIERS = {"mld": Decimal(10) ** 9, "mln": Decimal(10) ** 6, "tys": Decimal(1000), "tys.": Decimal(1000)}
PERCENT = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{1,2})?)\s*(?:%|proc\b|procent)", re.IGNORECASE)
FILE_TYPES = {"pdf", "doc", "docx", "odt", "rtf", "xls", "xlsx", "ods", "zip", "7z", "rar"}
FILE_DETAILS = re.compile(r"\(\s*([a-z0-9]{2,4})\s+[\d.,]+\s*[kmg]?b\s*\)", re.IGNORECASE)
# A link pasted with a browser extension's viewer in front of it: chrome-extension://<id>/https://...
WRAPPED = re.compile(r"^chrome-extension://[a-z]+/(https?://.+)$", re.IGNORECASE)
# A whole address pasted after something else: "2027:https://host/...", "/umbraco/plugins/:https:/host/...". Only
# when no query precedes it, so that a redirect's parameter (?url=https://...) is not taken for the link
PASTED = re.compile(r"^[^?#=]+?(https?):/+(?=[a-z0-9])(.+)$", re.IGNORECASE)
# Characters a URL keeps as they are; % too, so an escape the page already made stays one
URL_SAFE = "!#$%&'()*+,/:;=?@[]~"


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

    page.fact("call_code", _only(code for text in stated for code in _call_codes(text)))
    if headline:
        status = headline.select_one("span.title")
        page.fact("status", inline(status) if status else None)
        for name, (selector, word) in WINDOW.items():
            found = headline.select_one(selector)
            page.fact(name, _day(inline(found), word) if found else None)
    page.fact("selection_mode", _selection_mode([*stated, texts.get("who_may_apply", "")]))
    for field in TEXT_SECTIONS.values():
        text = texts.get(field)
        if field == "budget" and text:
            text = _in_force(text)
        page.fact(field, text)
        if field == "funding_level" and text:
            page.fact("max_funding_pct", _only(_percentages(text)))
        if field == "budget" and text:
            page.fact("budget_pln", _only(_amounts(text)))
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


def _only(values: Iterable[str]) -> str | None:
    """The value when the text gives exactly one; several different ones say nothing for sure."""
    distinct = set(values)
    return distinct.pop() if len(distinct) == 1 else None


def _call_codes(text: str) -> Iterator[str]:
    for found in CALL_CODE.finditer(text):
        code = call_code(found.group(0))
        if code:
            yield code


def _day(text: str, word: str) -> str | None:
    found = re.fullmatch(rf"{word}\s+(\d{{2}})\.(\d{{2}})\.(\d{{4}})", text)
    if not found:
        return None
    try:
        return date(int(found[3]), int(found[2]), int(found[1])).isoformat()
    except ValueError:
        return None


def _selection_mode(texts: list[str]) -> str | None:
    text = "\n".join(texts)
    non_competitive, competitive = bool(NON_COMPETITIVE.search(text)), bool(COMPETITIVE.search(text))
    if non_competitive != competitive:
        return "non_competitive" if non_competitive else "competitive"
    return None


def _in_force(text: str) -> str:
    """The section up to where the page marks the rest outdated."""
    found = OUTDATED.search(text)
    return text[: found.start()].strip() if found else text


def _amounts(text: str) -> Iterator[str]:
    for digits, cents, multiplier, *_ in AMOUNT.findall(text):
        value = Decimal(re.sub(r"\D", "", digits) + (f".{cents}" if cents else ""))
        yield format(value * MULTIPLIERS.get(multiplier.lower(), Decimal(1)), "f")


def _percentages(text: str) -> Iterator[str]:
    for number in PERCENT.findall(text):
        value = Decimal(number.replace(",", "."))
        if value <= 100:
            yield format(value.normalize(), "f")


def _documents(body: Tag, section: str, base_url: str) -> Iterator[Document]:
    current = True
    for node in body.descendants:
        if isinstance(node, NavigableString):
            if OUTDATED.search(node) and node.find_parent("a") is None:
                current = False
            continue
        if not isinstance(node, Tag) or node.name != "a" or not node.get("href"):
            continue
        url = _absolute(str(node["href"]), base_url)
        if url:
            yield Document(url, inline(node) or None, section, _file_type(url, node), current)


def _absolute(href: str, base_url: str) -> str | None:
    """The link as a URL to fetch: resolved against the page, without its fragment, spaces and Polish letters
    percent-encoded (the site writes some file names raw); otherwise as the page gives it."""
    href = href.strip()
    if wrapped := WRAPPED.match(href):
        href = wrapped.group(1)
    elif not re.match(r"https?:", href, re.IGNORECASE) and (pasted := PASTED.match(href)):
        href = f"{pasted.group(1).lower()}://{pasted.group(2)}"
    parts = urlsplit(urljoin(base_url, href))
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return quote(parts._replace(fragment="").geturl(), safe=URL_SAFE)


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
