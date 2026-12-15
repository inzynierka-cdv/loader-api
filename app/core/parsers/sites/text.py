"""What site readers take from the free text under a fixed heading, and how they make a link absolute.

Only the plainest forms become values: one amount in złoty, one percentage, one call number. A text that gives
several different ones says nothing for sure, so the reader gives none.
"""

import re
from collections.abc import Iterable, Iterator
from decimal import Decimal
from urllib.parse import quote, urljoin, urlsplit

from app.core.cleaning import CALL_CODE, call_code

# What a section lists after one of these is no longer in force ("Nieaktualne:", "Wersje archiwalne:")
OUTDATED = re.compile(r"nieaktualn|archiwaln", re.IGNORECASE)
NON_COMPETITIVE = re.compile(r"niekonkurencyjn|pozakonkursow", re.IGNORECASE)
COMPETITIVE = re.compile(r"(?<!nie)konkurencyjn", re.IGNORECASE)
# 47 420 119 PLN, 8 626 000,00 zł, 5 mln zł; the currency right after the number (słownie: ... złotych is not one)
AMOUNT = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ .  ]\d{3})+|\d+)(?:,(\d{1,2}))?\s*(mld|mln|tys\.?)?\s*(?:zł|pln|złotych)"
    r"(?![a-ząćęłńóśźż])",
    re.IGNORECASE,
)
MULTIPLIERS = {"mld": Decimal(10) ** 9, "mln": Decimal(10) ** 6, "tys": Decimal(1000), "tys.": Decimal(1000)}
PERCENT = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{1,2})?)\s*(?:%|proc\b|procent)", re.IGNORECASE)
FILE_TYPES = {"pdf", "doc", "docx", "odt", "rtf", "xls", "xlsx", "ods", "zip", "7z", "rar"}
# A link pasted with a browser extension's viewer in front of it: chrome-extension://<id>/https://...
WRAPPED = re.compile(r"^chrome-extension://[a-z]+/(https?://.+)$", re.IGNORECASE)
# A whole address pasted after something else: "2027:https://host/...", "/umbraco/plugins/:https:/host/...". Only
# when no query precedes it, so that a redirect's parameter (?url=https://...) is not taken for the link
PASTED = re.compile(r"^[^?#=]+?(https?):/+(?=[a-z0-9])(.+)$", re.IGNORECASE)
# Characters a URL keeps as they are; % too, so an escape the page already made stays one
URL_SAFE = "!#$%&'()*+,/:;=?@[]~"


def only(values: Iterable[str]) -> str | None:
    """The value when the text gives exactly one; several different ones say nothing for sure."""
    distinct = set(values)
    return distinct.pop() if len(distinct) == 1 else None


def call_codes(text: str) -> Iterator[str]:
    for found in CALL_CODE.finditer(text):
        code = call_code(found.group(0))
        if code:
            yield code


def selection_mode(texts: list[str]) -> str | None:
    text = "\n".join(texts)
    non_competitive, competitive = bool(NON_COMPETITIVE.search(text)), bool(COMPETITIVE.search(text))
    if non_competitive != competitive:
        return "non_competitive" if non_competitive else "competitive"
    return None


def in_force(text: str) -> str:
    """The section up to where the page marks the rest outdated."""
    found = OUTDATED.search(text)
    return text[: found.start()].strip() if found else text


def amounts(text: str) -> Iterator[str]:
    for digits, cents, multiplier, *_ in AMOUNT.findall(text):
        value = Decimal(re.sub(r"\D", "", digits) + (f".{cents}" if cents else ""))
        yield format(value * MULTIPLIERS.get(multiplier.lower(), Decimal(1)), "f")


def percentages(text: str) -> Iterator[str]:
    for number in PERCENT.findall(text):
        value = Decimal(number.replace(",", "."))
        if value <= 100:
            yield format(value.normalize(), "f")


def absolute(href: str, base_url: str) -> str | None:
    """The link as a URL to fetch: resolved against the page, without its fragment, spaces and Polish letters
    percent-encoded (sites write some file names raw); otherwise as the page gives it."""
    href = href.strip()
    if wrapped := WRAPPED.match(href):
        href = wrapped.group(1)
    elif not re.match(r"https?:", href, re.IGNORECASE) and (pasted := PASTED.match(href)):
        href = f"{pasted.group(1).lower()}://{pasted.group(2)}"
    parts = urlsplit(urljoin(base_url, href))
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return quote(parts._replace(fragment="").geturl(), safe=URL_SAFE)
