"""Readers of single sites' call pages (wrapper per site).

The generic `page` reader keeps a page's readable text for the model. A site whose call pages share one template
gets a reader of its own, which takes facts from the template's fixed places: a heading the site always prints, a
field it always fills. A reader never guesses: what it cannot find stays out, and the page still gets its text.

contracts/call_page.yaml assigns hosts to readers (parser.page.sites). Each reader has tests on pages saved from
its site (tests/fixtures/pages/<site>/).
"""

from collections.abc import Callable

from bs4 import BeautifulSoup

from app.core.parsers.sites import funduszeunijne, govpl
from app.core.parsers.sites.base import FIELDS, Document, SitePage

# (the page's tree, which a reader must leave as it found it; the page's URL, for its relative links)
SiteReader = Callable[[BeautifulSoup, str], SitePage]

SITE_PARSERS: dict[str, SiteReader] = {
    "funduszeunijne": funduszeunijne.read,
    "govpl": govpl.read,
}

__all__ = ["FIELDS", "SITE_PARSERS", "Document", "SitePage", "SiteReader"]
