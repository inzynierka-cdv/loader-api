"""Deterministic checks of the model's answer, before anything reaches silver.

The model may invent a fact; it cannot invent a quote that the text contains. A fact survives only when
its `evidence` occurs in the call's text (after normalising case, whitespace, quotes and dashes) and its
values make sense. Dropped facts are kept with the reason, for the evaluation and for tuning the prompt.

Code, not the model, then says how sure a kept fact is (data lineage), from where its quote is:
  * in the regulamin or the criteria (app.extraction.input.segments): 'document', with the document's address.
    Such a fact may exclude a call, so it must also pass the stricter checks: every number of the fact is in
    the quote, every PKD code it names too. A fact that fails them stays, as 'llm' with the reason in
    `downgraded`;
  * elsewhere (the listing, the call's page): 'llm';
  * a guess from the description (pkd_guess, activity_profiles): 'inferred', wherever its quote is.
Each kept fact carries `confidence` and `document_url` next to its values.
"""

import re
import unicodedata
from datetime import date
from typing import Any

from app.extraction.input import GAP, segments
from app.extraction.schema import (
    INFERRED_FIELDS,
    AidFact,
    AmountFact,
    AreasFact,
    BudgetFact,
    CallExtraction,
    CompanyAgeFact,
    ConsortiumFact,
    Fact,
    FiscalYearsFact,
    InstitutionFact,
    IntensityBySizeFact,
    PercentFact,
    PercentRangeFact,
    PkdFact,
    PkdGuessFact,
    ProjectTimingFact,
    ProjectValueFact,
    RdFact,
    SpecialisationFact,
)

# "62.01.Z", "6201Z", "62.01", "62": the same shapes the backend accepts in a company profile
_PKD = re.compile(r"\d{2}(\.?\d{1,2})?(\.?\d)?(\.?[A-Z])?")
_QUOTES = str.maketrans({"„": '"', "”": '"', "“": '"', "«": '"', "»": '"', "‘": "'", "’": "'", "–": "-", "—": "-"})
_SPACE = re.compile(r"\s+")
MIN_EVIDENCE_CHARS = 3
DOCUMENT_KINDS = ("regulation", "criteria")
# A number as Polish documents write it: 2 000 000, 2.000.000,00, 1,5 mln, 85%, 300 tys.
_NUMBER = re.compile(
    r"(?<![\d,.])(\d{1,3}(?:[  .]\d{3})+|\d+)(?:,(\d+))?(?:\.(\d+)(?![\d]))?\s*"
    r"(mld|miliard\w*|mln|milion\w*|tys\.?|tysi[eę]c\w*)?",
    re.IGNORECASE,
)
# In this order: "miliard" also starts with "mil"
_MULTIPLIERS = {"mld": 1e9, "miliard": 1e9, "mln": 1e6, "milion": 1e6, "tys": 1e3}
# Number words up to twelve: "trzy lata", "dwóch zamkniętych lat obrotowych"
_WORDS = {
    "jeden": 1, "jednego": 1, "jednym": 1, "dwa": 2, "dwóch": 2, "dwu": 2, "trzy": 3, "trzech": 3,
    "cztery": 4, "czterech": 4, "pięć": 5, "pięciu": 5, "sześć": 6, "sześciu": 6, "siedem": 7, "siedmiu": 7,
    "osiem": 8, "ośmiu": 8, "dziewięć": 9, "dziewięciu": 9, "dziesięć": 10, "dziesięciu": 10,
    "jedenaście": 11, "dwanaście": 12, "dwunastu": 12,
}
_NUMBER_TOLERANCE = 0.005
MAX_MONTHS = 600

type Rejection = dict[str, Any]


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES).lower()
    return _SPACE.sub(" ", text).strip()


def pkd_code(raw: str) -> str | None:
    """A PKD code in one canonical shape ("62.01.Z"), or None when it is not one."""
    code = re.sub(r"\s+", "", raw).upper().rstrip(".")
    if not _PKD.fullmatch(code):
        return None
    digits = re.sub(r"\D", "", code)
    letter = code[-1] if code[-1].isalpha() else ""
    parts = [digits[:2]]
    if len(digits) > 2:
        parts.append(digits[2:4])
    if len(digits) > 4:
        parts.append(digits[4:])
    if letter:
        parts.append(letter)
    return ".".join(parts)


def numbers_in(quote: str) -> list[float]:
    """Every number a quote states, in full units: '1,5 mln zł' is 1 500 000, 'trzy lata' is 3."""
    found: list[float] = []
    for match in _NUMBER.finditer(unicodedata.normalize("NFKC", quote)):
        whole, decimals, dotted, unit = match.groups()
        digits = re.sub(r"[  .]", "", whole)
        value = float(f"{digits}.{decimals or dotted or 0}")
        if unit:
            value *= next(factor for prefix, factor in _MULTIPLIERS.items() if unit.lower().startswith(prefix))
        found.append(value)
    words = re.findall(r"\w+", quote.lower())
    found += [float(_WORDS[word]) for word in words if word in _WORDS]
    return found


def _stated(number: float, stated: list[float]) -> bool:
    return any(abs(number - value) <= _NUMBER_TOLERANCE * max(abs(number), 1) for value in stated)


_NEGATED_YEARS = re.compile(
    r"\b(?:nie wymaga(?:my| się|ją)?|nie jest wymagane|nie musi|bez wymogu|nie ma obowiązku)"
    r"[^.!?;]{0,100}\bobrotow"
)
_NEGATED_MINIMIS = re.compile(
    r"\b(?:nie (?:stanowi|jest|udziela|przewiduje|obejmuje|będzie|może)|bez|z wyłączeniem)"
    r"[^.!?;]{0,65}\bde minimis\b|\bde minimis nie (?:jest|będzie|może)"
)


def _contradiction(fact: Fact, haystack: str) -> str | None:
    if isinstance(fact, FiscalYearsFact):
        negation = _NEGATED_YEARS
    elif isinstance(fact, AidFact) and "de_minimis" in fact.basis:
        negation = _NEGATED_MINIMIS
    else:
        return None
    # The model sometimes starts the quote just after "nie wymaga się".
    quote = normalize(fact.evidence)
    for match in re.finditer(re.escape(quote), haystack):
        context = haystack[max(0, match.start() - 120):match.end() + 40]
        start = min(120, match.start())
        if any(m.start() < start + len(quote) and m.end() > start for m in negation.finditer(context)):
            return "negated_evidence"
    return None


def validate(extraction: CallExtraction, text: str) -> tuple[dict[str, Any], list[Rejection]]:
    """The facts worth keeping, as plain JSON with their provenance, and the rejected ones with a reason."""
    parts = [(segment, normalize(segment.text)) for segment in segments(text)]
    haystack = normalize(text)
    kept: dict[str, Any] = {}
    rejected: list[Rejection] = []
    for name in CallExtraction.model_fields:
        fact: Fact | None = getattr(extraction, name)
        if fact is None:
            continue
        value = fact.model_dump()
        problem = _evidence_problem(fact.evidence, haystack) or _value_problem(fact, value, haystack)
        if not problem and not any(normalize(fact.evidence) in body for _, body in parts):
            problem = "evidence_outside_source"
        problem = problem or _contradiction(fact, haystack)
        if problem:
            rejected.append({"field": name, "reason": problem, "fact": fact.model_dump()})
            continue
        kept[name] = {**value, **_provenance(name, fact, value, parts)}
    return kept, rejected


def _provenance(name: str, fact: Fact, value: dict[str, Any], parts: list) -> dict[str, Any]:
    if name in INFERRED_FIELDS:
        return {"confidence": "inferred", "document_url": None}
    quote = normalize(fact.evidence)
    # A sentence on the page and in the regulamin is the regulamin's
    document = next(
        (segment for segment, body in parts if segment.kind in DOCUMENT_KINDS and quote in body), None
    )
    if document is None:
        return {"confidence": "llm", "document_url": None}
    downgraded = _document_problem(fact, value, fact.evidence)
    if downgraded:
        return {"confidence": "llm", "document_url": document.url, "downgraded": downgraded}
    return {"confidence": "document", "document_url": document.url}


def _document_problem(fact: Fact, value: dict[str, Any], evidence: str) -> str | None:
    """What keeps a fact quoted from a document from binding: a number or a code its quote does not state."""
    stated = numbers_in(evidence)
    numbers: list[float] = []
    if isinstance(fact, AmountFact):
        numbers = [value["min"], value["max"]]
    elif isinstance(fact, BudgetFact):
        numbers = [value["amount"]]
    elif isinstance(fact, PercentRangeFact):
        numbers = [value["min_percent"], value["max_percent"]]
    elif isinstance(fact, PercentFact):
        numbers = [value["min_percent"]]
    elif isinstance(fact, ProjectValueFact):
        numbers = [value["min_eligible_cost"], value["max_eligible_cost"]]
    elif isinstance(fact, IntensityBySizeFact):
        numbers = [value[size] for size in ("micro", "small", "medium", "large")]
    elif isinstance(fact, AidFact) and "de_minimis" in value["basis"]:
        if "de minimis" not in normalize(evidence):
            return "basis_not_in_quote"
    elif isinstance(fact, FiscalYearsFact):
        if not re.search(r"\bobrotow", normalize(evidence)):
            return "unit_not_in_quote"
        numbers = [value["min_closed_years"]]
    elif isinstance(fact, ConsortiumFact):
        numbers = [value["min_partners"]]
    elif isinstance(fact, RdFact):
        numbers = [value["min_trl"]]
    elif isinstance(fact, CompanyAgeFact):
        # "2 miesiące" cannot prove 24 months, even though 2 * 12 equals the prediction.
        periods = re.findall(
            r"\b(\d{1,3}|" + "|".join(_WORDS) + r")\s+(miesi\w*|lat\w*|rok\w*)\b", normalize(evidence)
        )
        stated_months = [
            (int(value) if value.isdigit() else _WORDS[value]) * (1 if unit.startswith("miesi") else 12)
            for value, unit in periods
        ]
        for months in (value["min_months"], value["max_months"]):
            if months is not None and months not in stated_months:
                return "number_not_in_quote"
    elif isinstance(fact, PkdFact):
        quoted = {pkd_code(code) for code in re.findall(r"\d{2}(?:\.?\d{1,2})?(?:\.?\d)?(?:\.?[A-Z])?\b", evidence.upper())}
        quoted.discard(None)
        # The same code, or one a level up or down ("62.01" in the quote for "62.01.Z")
        if not all(
            any(q == code or q.startswith(f"{code}.") or code.startswith(f"{q}.") for q in quoted)
            for code in value["allowed"] + value["excluded"]
        ):
            return "pkd_not_in_quote"
    if any(number is not None and not _stated(number, stated) for number in numbers):
        return "number_not_in_quote"
    return None


def _evidence_problem(evidence: str, haystack: str) -> str | None:
    quote = normalize(evidence)
    if normalize(GAP) in quote:
        return "evidence_crosses_gap"
    if len(quote) < MIN_EVIDENCE_CHARS:
        return "evidence_missing"
    if quote not in haystack:
        return "evidence_not_in_text"
    return None


def _value_problem(fact: Fact, value: dict[str, Any], haystack: str) -> str | None:
    """Checks the value in place: PKD codes are normalised, duplicates removed."""
    if "values" in value:
        value["values"] = list(dict.fromkeys(value["values"]))
        if value["values"] or value.get("open_to_any_entity"):
            return None
        return "empty"
    if isinstance(fact, PkdFact):
        for key in ("allowed", "excluded"):
            codes = [pkd_code(code) for code in value[key]]
            if any(code is None for code in codes):
                return "pkd_invalid"
            value[key] = list(dict.fromkeys(codes))
        return None if value["allowed"] or value["excluded"] else "empty"
    if isinstance(fact, PkdGuessFact):
        codes = [pkd_code(code) for code in value["codes"]]
        if any(code is None for code in codes):
            return "pkd_invalid"
        value["codes"] = list(dict.fromkeys(codes))
        return None if value["codes"] else "empty"
    if isinstance(fact, AmountFact):
        return _range_problem(value["min"], value["max"], upper=None)
    if isinstance(fact, BudgetFact):
        return None if value["amount"] > 0 else "out_of_range"
    if isinstance(fact, InstitutionFact):
        value["name"] = _SPACE.sub(" ", value["name"]).strip()
        if not value["name"]:
            return "empty"
        # A name the model expanded or made up would replace the source's own; it must be the text's
        return None if normalize(value["name"]) in haystack else "name_not_in_text"
    if isinstance(fact, PercentRangeFact):
        return _range_problem(value["min_percent"], value["max_percent"], upper=100)
    if isinstance(fact, PercentFact):
        return _range_problem(value["min_percent"], None, upper=100)
    if isinstance(fact, ProjectValueFact):
        return _range_problem(value["min_eligible_cost"], value["max_eligible_cost"], upper=None)
    if isinstance(fact, CompanyAgeFact):
        return _range_problem(value["min_months"], value["max_months"], upper=MAX_MONTHS)
    if isinstance(fact, FiscalYearsFact):
        return None if 1 <= value["min_closed_years"] <= 10 else "out_of_range"
    if isinstance(fact, IntensityBySizeFact):
        percents = [value[size] for size in ("micro", "small", "medium", "large")]
        if all(percent is None for percent in percents):
            return "empty"
        return None if all(p is None or 0 < p <= 100 for p in percents) else "out_of_range"
    if isinstance(fact, AreasFact):
        # A place is a name the text gives, or nothing: it will be looked up in TERYT
        areas = []
        for area in value["areas"]:
            area["name"] = _SPACE.sub(" ", area["name"]).strip()
            if area["name"] and normalize(area["name"]) in haystack and area not in areas:
                areas.append(area)
        value["areas"] = areas
        return None if areas else "empty"
    if isinstance(fact, AidFact):
        value["basis"] = list(dict.fromkeys(value["basis"]))
        return None if value["basis"] else "empty"
    if isinstance(fact, SpecialisationFact):
        return None if value["kis_required"] or value["ris_required"] else "empty"
    if isinstance(fact, ConsortiumFact):
        partners = value["min_partners"]
        return None if partners is None or 2 <= partners <= 50 else "out_of_range"
    if isinstance(fact, RdFact):
        trl = value["min_trl"]
        return None if trl is None or 1 <= trl <= 9 else "out_of_range"
    if isinstance(fact, ProjectTimingFact):
        if value["end_by"] is not None:
            try:
                value["end_by"] = date.fromisoformat(value["end_by"]).isoformat()
            except ValueError:
                return "date_invalid"
        return None if value["end_by"] is not None or value["start_after_application"] is not None else "empty"
    return None


def _range_problem(low: float | None, high: float | None, upper: float | None) -> str | None:
    if low is None and high is None:
        return "empty"
    for number in (low, high):
        if number is not None and (number < 0 or (upper is not None and number > upper)):
            return "out_of_range"
    if low is not None and high is not None and low > high:
        return "min_above_max"
    return None
