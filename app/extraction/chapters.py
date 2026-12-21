"""Whole sections in source order. No regex decides eligibility or answers a model field."""

import re
from dataclasses import dataclass, replace
from typing import Any

from pydantic import field_validator

from app.extraction import compact
from app.extraction.input import GAP, MARKER, segments, text_hash
from app.extraction.schema import CallExtraction
from app.extraction.validate import normalize, validate

VERSION = "v8-chapters"


class Answer(CallExtraction):
    uncertain_fields: list[str]

    @field_validator("uncertain_fields")
    @classmethod
    def check_fields(cls, fields: list[str]) -> list[str]:
        if not set(fields).issubset(compact.FIELDS):
            raise ValueError("unknown field marked uncertain")
        return list(dict.fromkeys(fields))


# Use one level for selection. Nested paragraphs, lists and tables stay with their parent.
_CHAPTER = re.compile(r"^rozdział\s+([IVXLCDM]+|\d+[a-z]?)\b(?:[.:\s–-]+(.*))?$", re.I)
_PARAGRAPH = re.compile(r"^§\s*(\d+[a-z]?)\b(?:[.:\s–-]+(.*))?$", re.I)
_NUMBERED = re.compile(r"^(\d{1,2})\.\s+([A-ZĄĆĘŁŃÓŚŹŻ].{1,145})$")
_REFERENCE = re.compile(r"(§{1,2}|\brozdzia[łl](?:u|em|ach|y|e)?|\brozd\.)\s*(\d+[a-z]?|[ivxlcdm]+)\b", re.I)
# Skip only recognisably procedural material. Unknown headings stay in scope.
_PROCEDURE = re.compile(
    r"^(?:zasady komunikacji|korespondencja|kontakt\b|procedura (?:odwoławcza|składania|wyjaśnień)|"
    r"tryb odwoławczy|sposób (?:sporządzenia|złożenia|składania)|termin (?:i miejsce )?składania|"
    r"podpisanie umowy|zakończenie postępowania|podstaw[ay] prawn|spis załączników)", re.I,
)
_PROTECT = re.compile(
    r"wyjąt|zastrzeż|nie dotyczy|wyłącze|wyłącznie|chyba że|odstępstw|odmienn|nie mogą|"
    r"uprawnion|kwalifikowaln|wkład|%|budżet|alokacj|kwot[ay]|zł\b|euro\b|de minimis|"
    r"\bmśp\b|przedsiębior|obrotow|prowadzi\w* działalnoś|pomoc publiczn|partnerstw|konsorcj|"
    r"warunkiem|kryteri\w+ dostępu|okres realizacji|zakończeni\w+ projektu", re.I,
)


@dataclass(frozen=True)
class Section:
    heading: str
    text: str
    line: int
    url: str
    selected: bool

    def locator(self, quote: str) -> dict[str, Any]:
        # A chapter can contain several § headings. Use only a unique match.
        lines = self.text.splitlines()
        starts = [i for i, line in enumerate(lines) if _PARAGRAPH.fullmatch(line)]
        paragraphs = [lines[i] for i, end in zip(starts, starts[1:] + [len(lines)])
                      if quote in normalize(" ".join(lines[i:end]))]
        return {"section": self.heading, "section_line": self.line, "document_url": self.url,
                "paragraph": paragraphs[0] if len(paragraphs) == 1 else None}


def _headings(lines: list[str]) -> list[tuple[int, str]]:
    """Ignore dotted TOC entries, wrapped headings in the TOC and nested numeric lists."""
    start = 0
    for i, line in enumerate(lines[:100]):
        if re.fullmatch(r"(?:\d+\.\s*)?spis treści", line, re.I):
            entries = [j for j in range(i + 1, min(i + 120, len(lines)))
                       if re.search(r"\.{3,}\s*\d+$", lines[j])]
            if entries:
                start = entries[-1] + 1
            break
    for pattern in (_CHAPTER, _PARAGRAPH, _NUMBERED):
        result = []
        last = 0
        for i in range(start, len(lines)):
            line = lines[i]
            match = pattern.fullmatch(line)
            if not match or "..." in line or len(line) > 160:
                continue
            title = match[2] or ""
            if pattern is _NUMBERED:
                number = int(match[1])
                if number <= last or title.endswith((".", ";", ":", ",")):
                    continue
                last = number
            elif title and (title[0].islower() or title.startswith(("ust.", "pkt", "lit."))):
                continue  # a reference at a line break
            if (not title and i + 1 < len(lines) and 0 < len(lines[i + 1]) <= 120
                    and not lines[i + 1].endswith((".", ";"))):
                line += " " + lines[i + 1]
            result.append((i, line))
        if len(result) >= 2 or (result and pattern is not _NUMBERED):
            return result
    return []


def split_document(body: str, url: str) -> list[Section]:
    lines = body.strip().splitlines()
    headings = _headings(lines)
    if not headings:
        return [Section("Cały dokument", body.strip(), 1, url, True)]
    if headings[0][0]:
        headings.insert(0, (0, "Wstęp"))
    sections = []
    for n, (start, heading) in enumerate(headings):
        end = headings[n + 1][0] if n + 1 < len(headings) else len(lines)
        text = "\n".join(lines[start:end]).strip()
        title = re.sub(r"^(?:(?:§|rozdział)\s*(?:\d+[a-z]?|[ivxlcdm]+)|\d+\.)[.:\s–-]*", "", heading, flags=re.I)
        keep = not _PROCEDURE.match(title) or bool(_PROTECT.search(text))
        sections.append(Section(heading, text, start + 1, url, keep))

    # Restore referenced sections, including transitive references. Keep the whole document
    # if a target is missing/ambiguous, nested or expressed as a range.
    kept = {i for i, sec in enumerate(sections) if sec.selected}
    if not kept:
        kept.update(range(len(sections)))
    pending = list(kept)
    while pending and len(kept) < len(sections):
        section = sections[pending.pop()]
        for ref in _REFERENCE.finditer(section.text):
            if ref.start() == 0 and section.heading.startswith(ref[0]):
                continue
            if ref.start() and section.text[ref.start() - 1] == "\n" and _CHAPTER.fullmatch(section.heading):
                line = section.text[ref.start():].partition("\n")[0]
                nested = _PARAGRAPH.fullmatch(line)
                if nested and (not nested[2] or nested[2][0].isupper()):
                    continue
            if re.match(r"\s*(?:ust\.\s*\d+\s*)?(?:rozporządzenia|ustawy)\b",
                        section.text[ref.end():], re.I):
                continue  # explicit citation of an external law
            pattern = _PARAGRAPH if ref[1].startswith("§") else _CHAPTER
            targets = [i for i, sec in enumerate(sections)
                       if (m := pattern.fullmatch(sec.heading)) and m[1].lower() == ref[2].lower()]
            if len(targets) != 1 or re.match(r"\s*(?:[-–,]|i\b|oraz\b)\s*(?:\d|[IVXLCDM]+\b)", section.text[ref.end():]):
                kept.update(range(len(sections)))
                break
            if targets[0] not in kept:
                kept.add(targets[0])
                pending.append(targets[0])
    return [replace(s, selected=i in kept) for i, s in enumerate(sections)]


@dataclass(frozen=True, kw_only=True)
class Plan(compact.Plan):
    version = VERSION
    sections: tuple[Section, ...]

    def resolve(self, answer: CallExtraction) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        kept, rejected = validate(answer, self.text)
        for name in getattr(answer, "uncertain_fields", []):
            fact = kept.pop(name, None)
            rejected.append({"field": name, "reason": "uncertain_context", "fact": fact})
        # Locate the actual quote in the original section. Never trust a generated locator.
        indexed = [(s, normalize(s.text)) for s in self.sections if s.selected]
        listing = normalize(segments(self.text)[0].text)
        for name, fact in list(kept.items()):
            quote = normalize(fact["evidence"])
            hits = [(s, body.count(quote)) for s, body in indexed if quote in body]
            if not hits and quote in listing and fact["confidence"] != "document":
                fact["method"] = "chapters"
                continue
            if len(hits) != 1 or hits[0][1] != 1:
                del kept[name]
                rejected.append({"field": name, "reason": "ambiguous_section", "fact": fact})
                continue
            section, _ = hits[0]
            fact.update(section.locator(quote), method="chapters", review_required=True)
            # Even a verbatim quote can omit a qualification. No hard criteria in this mode.
            if fact["confidence"] == "document":
                fact["confidence"] = "llm"
        return kept, rejected


def prepare(source: str) -> Plan:
    parts = segments(source)
    output = [parts[0].text.rstrip()]
    sections = []
    for marker, part in zip(MARKER.finditer(source), parts[1:], strict=True):
        output.append(marker.group())
        document = split_document(part.text, part.url)
        sections.extend(document)
        for section in document:
            if section.selected:
                output.extend([f"[Sekcja od wiersza {section.line}]", section.text])
            elif output[-1] != GAP:
                output.append(GAP)
    return Plan("\n".join(output), text_hash(source), {}, sections=tuple(sections))
