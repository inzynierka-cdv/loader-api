"""Opt-in v7. Resolve unambiguous fields on the full material before selecting passages for Gemini."""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, create_model

from app.extraction.input import GAP, KEYWORDS, MARKER, STRONG, segments, text_hash
from app.extraction.schema import CallExtraction
from app.extraction.validate import normalize, numbers_in, validate

VERSION = "v7"
FIELDS = tuple(CallExtraction.model_fields)
CAPS = {"regulation": 12_000, "criteria": 6_000}
_PERCENT = r"(?P<number>\d{1,3}(?:,\d{1,2})?)\s*%\s*(?:(?:wydatków|kosztów) kwalifikowalnych)?"
_RULES = {
    "own_contribution": (
        r"wkład\w* własn",
        r"minimalny wkład własny(?: wnioskodawcy| beneficjenta)?(?: wynosi|:)\s*" + _PERCENT,
    ),
    "aid_intensity": (
        r"poziom\w* dofinans|intensywnoś",
        r"maksymalny poziom dofinansowania(?: projektu)?(?: wynosi|:)\s*" + _PERCENT,
    ),
    "company_age": (
        r"prowadzi\w* działalnoś|okres\w* działalnoś|wiek\w* przedsiębiorstw",
        r"wnioskodawca musi prowadzić działalność gospodarczą od co najmniej (?P<number>\d{1,3}) miesięcy",
    ),
    "fiscal_years": (
        r"\bobrotow",
        r"wnioskodawca musi (?:mieć|posiadać) (?:co najmniej )?"
        r"(?P<number>\d{1,2}|jeden|dwa|trzy|cztery|pięć) zamknięt\w+ (?:rok|lata|lat) obrotow\w+",
    ),
}
_EXCEPTION = re.compile(r"^(?:z (?:wyjątkiem|zastrzeżeniem)|z wyłączeniem|chyba że|jednak|nie dotyczy|wyjątek)", re.I)
_PRIORITY = re.compile(
    r"koszt\w* kwalifik|wydatk\w* kwalifik|własnego|wkład własny|procent|%|wyjąt|zastrzeżeni|"
    r"nie dotyczy|nie (?:może|mogą|podlega)|prowadzi\w* działalnoś|651/2014|pomoc publiczn|"
    r"partnerstw|wnioskodawcą|beneficjentem|przedsiębiorstw|projekt musi|badawczo|dofinansowanie wynosi",
    re.I,
)


_PUBLIC_ONLY = re.compile(
    r"(?:wnioskodawcami mogą być|o dofinansowanie mogą ubiegać się|wnioski mogą składać) "
    r"wyłącznie (?:gminy|powiaty|jednostki samorządu terytorialnego)\."
)
_COMPANY_OR_EXCEPTION = re.compile(
    r"przedsiębior|\bfirm|\bmśp\b|\bmsp\b|startup|operator|grantobior|grantodaw|pośredni|"
    r"odbiorc|partner|konsorcj|bon[yó ]|pomoc\w* publiczn|de minimis|działalnoś\w* gospodarcz|"
    r"wyjąt|zastrzeżeni|nie dotyczy|dopuszcza|również|także|z wyłączeniem"
)


def public_only(source: str) -> bool:
    """A closed list in the rules, never inferred from silence on the portal. Only suppress a model request."""
    if _COMPANY_OR_EXCEPTION.search(normalize(source)):
        return False
    statements = [
        normalize(line) for part in segments(source)[1:] for line in part.text.splitlines()
        if re.search(r"wnioskodawc|ubiegać się|wnioski mogą składać|uprawnion|beneficjen", line, re.I)
    ]
    return len(statements) == 1 and bool(_PUBLIC_ONLY.fullmatch(statements[0]))


def _rules(source: str) -> dict[str, Any]:
    """Only complete statements. Another mention, even a possible exception, leaves the group to Gemini."""
    parts = segments(source)
    lines = [line.strip() for part in parts[1:] for line in part.text.splitlines()]
    result = {}
    for field, (topic, pattern) in _RULES.items():
        mentions = [i for i, line in enumerate(lines) if re.search(topic, line, re.I)]
        if len(mentions) != 1:
            continue
        i = mentions[0]
        if i and lines[i - 1].endswith((",", ":")):
            continue
        if i + 1 < len(lines) and _EXCEPTION.match(lines[i + 1]):
            continue
        evidence = lines[i]
        match = re.fullmatch(r"(?:\d+[.)] )?" + pattern + r"\.", normalize(evidence))
        if not match:
            continue
        value = numbers_in(match["number"])[0]
        if field == "company_age":
            fact = {"min_months": int(value), "max_months": None}
        elif field == "fiscal_years":
            fact = {"min_closed_years": int(value)}
        elif field == "aid_intensity":
            fact = {"min_percent": None, "max_percent": value}
        else:
            fact = {"min_percent": value}
        result[field] = {**fact, "evidence": evidence}
    if not result:
        return {}
    kept, _ = validate(CallExtraction.model_validate({**dict.fromkeys(FIELDS), **result}), source)
    return {name: {**fact, "method": "rule"} for name, fact in kept.items() if fact["confidence"] == "document"}


def _paragraphs(body: str) -> list[str]:
    """Keep wrapped PDF lines together. Never detach an exception from its preceding condition."""
    blocks: list[str] = []
    for line in body.strip().splitlines():
        if not line.strip():
            continue
        if blocks and line != GAP and blocks[-1] != GAP and (
            _EXCEPTION.match(line) or (
                not blocks[-1].endswith((".", ";", "!", "?"))
                and not re.match(r"^(?:§|\d+[.)]\s)", line)
                and len(blocks[-1]) + len(line) < 1600
            )
        ):
            blocks[-1] += "\n" + line
        else:
            blocks.append(line)
    return blocks


def passages(body: str, cap: int, seen: set[str], known: set[str]) -> str:
    blocks = _paragraphs(body)

    def score(block: str) -> int:
        # Dense procedural references to the applicant should not outrank a short restriction.
        return 4 * bool(_PRIORITY.search(block)) + 3 * bool(STRONG.search(block)) + bool(KEYWORDS.search(block))

    if len(body) <= cap and all(b not in seen and b not in known for b in blocks):
        seen.update(blocks)
        return body.strip()
    ranked = [(i, score(block)) for i, block in enumerate(blocks) if block != GAP]
    whole = len(body) <= cap
    chosen = set()
    for i, weight in sorted(ranked, key=lambda pair: -pair[1]):
        block = blocks[i]
        if not weight and not whole:
            continue
        if block in known or block in seen or len(block) + len(GAP) + 2 > cap:
            continue
        chosen.add(i)
        cap -= len(block) + len(GAP) + 2
        seen.add(block)
    if not chosen and len(blocks) == 1 and len(blocks[0]) > cap and blocks[0] not in seen and blocks[0] not in known:
        # A dense single paragraph can exceed the budget on its own.
        return body[:max(0, cap - len(GAP) - 1)] + "\n" + GAP
    result = []
    previous = -1
    for i in sorted(chosen):
        if i != previous + 1:
            result.append(GAP)
        result.append(blocks[i])
        previous = i
    return "\n".join(result)


@dataclass(frozen=True)
class Plan:
    version = VERSION
    text: str
    source_hash: str
    confirmed: dict[str, Any]
    skip: bool = False

    @property
    def requested(self) -> tuple[str, ...]:
        if self.skip:
            return ()
        return tuple(field for field in FIELDS if field not in self.confirmed)

    @property
    def cache_key(self) -> str:
        # A change outside the selected paragraphs also invalidates the answer.
        return text_hash(json.dumps([self.version, self.source_hash, self.requested, self.text], ensure_ascii=False))

    def resolve(self, answer: CallExtraction) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        # Only the current source supplies confirmed facts. No carry-over from older documents.
        if any(getattr(answer, name) is not None for name in self.confirmed):
            raise ValueError("answer contains a field outside the request")
        kept, rejected = validate(answer, self.text)
        return {**self.confirmed, **kept}, rejected


def prepare(source: str) -> Plan:
    if public_only(source):
        return Plan("", text_hash(source), {}, skip=True)
    confirmed = _rules(source)
    known = {fact["evidence"] for fact in confirmed.values()}
    parts = segments(source)
    output = [parts[0].text.rstrip()]
    seen: set[str] = set()
    for marker, part in zip(MARKER.finditer(source), parts[1:], strict=True):
        selected = passages(part.text, CAPS[part.kind], seen, known)
        if selected:
            output.extend([marker.group(), selected])
    return Plan("\n".join(output), text_hash(source), confirmed)


@lru_cache(maxsize=32)
def response_schema(requested: tuple[str, ...]) -> type[BaseModel]:
    if requested == FIELDS:
        return CallExtraction
    return create_model(
        "RequestedExtraction", __config__=CallExtraction.model_config,
        **{name: (CallExtraction.model_fields[name].annotation, ...) for name in requested},
    )
