"""What a reader of one site gives: facts from the template's fixed places and the documents the page lists."""

from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

# Every fact a site reader may give, and what it holds. Views read them by these names (migration 019).
FIELDS = {
    "call_code": "the call's official number, when the page's fixed places give exactly one",
    "status": "the page's own status label as printed (AKTUALNY, PLANOWANY, ZAKOŃCZONY)",
    "opens_at": "first day of the application window, YYYY-MM-DD",
    "closes_at": "last day of the application window, YYYY-MM-DD",
    "selection_mode": "competitive or non_competitive, when the page says one and never the other",
    "who_may_apply": "text of the section on who may apply",
    "what_for": "text of the section on what the support pays for",
    "funding_level": "text of the section on the share of the costs the support covers",
    "max_funding_pct": "the only percentage funding_level gives",
    "budget": "text of the section on the money for the whole call, without what the page marks outdated",
    "budget_pln": "the only amount in złoty budget gives, in złoty",
}


@dataclass(frozen=True)
class Document:
    url: str
    title: str | None
    # The page's section that lists it (regulation, criteria, application_form, agreement, links; materials where
    # the site lists every file together): what the site says the link is, not a guess from its name
    section: str
    # pdf, docx, zip, ...; None for a web page
    file_type: str | None
    # False once the page marks it outdated ("Nieaktualne:", "Wersje archiwalne:")
    current: bool = True


@dataclass
class SitePage:
    facts: list[tuple[str, str]] = field(default_factory=list)
    documents: list[Document] = field(default_factory=list)

    def fact(self, name: str, value: str | None) -> None:
        if name not in FIELDS:
            raise ValueError(f"{name} is not a site fact; add it to FIELDS first")
        if value is not None and value.strip():
            self.facts.append((name, value.strip()))

    def document(self, document: Document) -> None:
        """A link the same section lists twice is one document."""
        if not any(known.url == document.url and known.section == document.section for known in self.documents):
            self.documents.append(document)

    def record(self, site: str) -> dict[str, Any]:
        """The part of the page's record that comes from the site's reader."""
        ordinals: Counter[str] = Counter()
        facts = []
        for name, value in self.facts:
            ordinals[name] += 1
            facts.append({"field": name, "value": value, "ordinal": ordinals[name]})
        documents = [{**asdict(document), "ordinal": n} for n, document in enumerate(self.documents, start=1)]
        return {"site": site, "facts": facts, "documents": documents}
