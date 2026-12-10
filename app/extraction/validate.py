"""Deterministic checks of the model's answer, before anything reaches silver.

The model may invent a fact; it cannot invent a quote that the text contains. A fact survives only when
its `evidence` occurs in the call's text (after normalising case, whitespace, quotes and dashes) and its
values make sense. Dropped facts are kept with the reason, for the evaluation and for tuning the prompt.
"""

import re
import unicodedata
from typing import Any

from app.extraction.schema import (
    AmountFact,
    BudgetFact,
    CallExtraction,
    Fact,
    InstitutionFact,
    PercentFact,
    PercentRangeFact,
    PkdFact,
    PkdGuessFact,
)

# "62.01.Z", "6201Z", "62.01", "62": the same shapes the backend accepts in a company profile
_PKD = re.compile(r"\d{2}(\.?\d{1,2})?(\.?\d)?(\.?[A-Z])?")
_QUOTES = str.maketrans({"„": '"', "”": '"', "“": '"', "«": '"', "»": '"', "‘": "'", "’": "'", "–": "-", "—": "-"})
_SPACE = re.compile(r"\s+")
MIN_EVIDENCE_CHARS = 3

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


def validate(extraction: CallExtraction, text: str) -> tuple[dict[str, Any], list[Rejection]]:
    """The facts worth keeping, as plain JSON, and the rejected ones with a reason."""
    haystack = normalize(text)
    kept: dict[str, Any] = {}
    rejected: list[Rejection] = []
    for name in CallExtraction.model_fields:
        fact: Fact | None = getattr(extraction, name)
        if fact is None:
            continue
        value = fact.model_dump()
        problem = _evidence_problem(fact.evidence, haystack) or _value_problem(fact, value, haystack)
        if problem:
            rejected.append({"field": name, "reason": problem, "fact": fact.model_dump()})
        else:
            kept[name] = value
    return kept, rejected


def _evidence_problem(evidence: str, haystack: str) -> str | None:
    quote = normalize(evidence)
    if len(quote) < MIN_EVIDENCE_CHARS:
        return "evidence_missing"
    if quote not in haystack:
        return "evidence_not_in_text"
    return None


def _value_problem(fact: Fact, value: dict[str, Any], haystack: str) -> str | None:
    """Checks the value in place: PKD codes are normalised, duplicates removed."""
    if "values" in value:
        value["values"] = list(dict.fromkeys(value["values"]))
        return None if value["values"] else "empty"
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
