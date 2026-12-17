"""The text the model reads for one call: its listing and page (silver.v_extraction_input), then its documents.

A regulamin runs to 50 pages and 100 000 characters, most of them procedure (how to file, how appeals work). A
document longer than its cap keeps the lines that speak of who may apply, money, places and conditions, with a few
lines around each (KEYWORDS), in their order; the cuts are marked with GAP. Everything here is deterministic: the
same documents give the same text, so the same hash, and the cache in silver.call_extraction holds.

Each document starts with a header line (=== Regulamin: <title> (<url>) ===). `segments` splits a text back at those
lines, so the validation can tell a quote from a document from one from the page, even in an input frozen for the
evaluation years ago.
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, text

ROLE_LABELS = {"regulation": "Regulamin", "criteria": "Kryteria"}
# Characters of one document the model reads; a shorter document is read whole
CAPS = {"regulation": 60_000, "criteria": 30_000}
# Lines kept around a line that matches, before and after
CONTEXT_BEFORE, CONTEXT_AFTER = 2, 4
GAP = "[…]"

KEYWORDS = re.compile(
    r"wnioskodaw|beneficjen|uprawnion|przedsi[eę]bior|\bm[śs]p\b|mikro|\bpkd\b|wyklucz|kwalifikow"
    r"|minimaln|maksymaln|warto[śs][ćc]\w*\s+(projektu|koszt|wydatk|dofinans)|intensywno|poziom\w*\s+dofinans"
    r"|wk[łl]ad\w*\s+w[łl]asn|de\s+minimis|pomoc\w*\s+(publiczn|regionaln|de)|rozporz[aą]dzeni|651/2014|gber"
    r"|konsorcj|partner|lider|obszar|\bgmin|powiat|podregion|miejsc\w*\s+realizacji|siedzib|oddzia[łl]"
    r"|teren\w*\s+wojew|prowadz\w*\s+dzia[łl]alno|okres\w*\s+(co\s+najmniej|nie\s+kr)|lat\s+obrotow|rok\w*\s+obrotow"
    r"|zamkni[eę]t\w*\s+(rok|lat)|\bkis\b|\bris\b|inteligentn\w*\s+specjaliz|\bb\s*\+\s*r\b|badawcz|\btrl\b"
    r"|gotowo[śs]ci\s+technolog|zako[ńn]czeni\w*\s+(realizacji|projektu)|rozpocz[eę]ci\w*\s+(realizacji|prac)"
    r"|efekt\w*\s+zach[eę]ty|alokacj|kwot\w*\s+(przeznaczon|dofinans|wsparcia)|bud[żz]et|limit|pu[łl]ap",
    re.IGNORECASE,
)
# Words that name a condition rather than talk about the procedure: a window with them is worth more
STRONG = re.compile(
    r"\bm[śs]p\b|mikro|\bpkd\b|wyklucz|minimaln|maksymaln|intensywno|de\s+minimis|konsorcj|obszar|powiat|\bgmin"
    r"|obrotow|\btrl\b|\bkis\b|\bris\b|inteligentn|kryteri\w*\s+dost[eę]p|mo[żz]e\s+by[ćc]|uprawnion|wy[łl][aą]cznie",
    re.IGNORECASE,
)
STRONG_WEIGHT = 3
MARKER = re.compile(r"^=== (Regulamin|Kryteria): (.*) \((\S+)\) ===$", re.MULTILINE)
_LABEL_ROLES = {label: role for role, label in ROLE_LABELS.items()}

_BASE_SQL = text(
    """
    SELECT call_number, input_text
    FROM silver.v_extraction_input
    WHERE CAST(:only AS text[]) IS NULL OR call_number = ANY(CAST(:only AS text[]))
    ORDER BY call_number
    """
)
_DOCUMENTS_SQL = text(
    """
    SELECT call_number, role, url, title, sha256, text
    FROM silver.v_call_document
    WHERE call_number = ANY(:numbers)
    ORDER BY call_number, role = 'criteria', ordinal, url
    """
)


@dataclass(frozen=True)
class Document:
    role: str  # regulation | criteria
    url: str
    title: str | None
    text: str


@dataclass(frozen=True)
class Segment:
    kind: str  # call (listing and page) | regulation | criteria
    url: str | None
    text: str


@dataclass(frozen=True)
class ExtractionInput:
    call_number: str
    input_text: str
    text_hash: str


def excerpt(body: str, cap: int) -> str:
    """The document whole when it fits, else the windows around keywords, in the document's order.

    When the windows run over the cap, the densest win: a window scores its keywords per character, a word that names
    a condition (STRONG) counting more. So a regulamin keeps its sections on applicants and costs over pages of
    procedure that mention the applicant at every step.
    """
    if len(body) <= cap:
        return body
    lines = body.split("\n")
    keep: set[int] = set()
    for i, line in enumerate(lines):
        if KEYWORDS.search(line):
            keep.update(range(max(0, i - CONTEXT_BEFORE), min(len(lines), i + CONTEXT_AFTER + 1)))
    windows: list[list[int]] = []
    for i in sorted(keep):
        if windows and i == windows[-1][-1] + 1:
            windows[-1].append(i)
        else:
            windows.append([i])

    def size(window: list[int]) -> int:
        return sum(len(lines[i]) + 1 for i in window) + len(GAP) + 1

    def score(window: list[int]) -> float:
        chunk = "\n".join(lines[i] for i in window)
        hits = len(KEYWORDS.findall(chunk)) + (STRONG_WEIGHT - 1) * len(STRONG.findall(chunk))
        return hits / max(len(chunk), 200)

    chosen: set[int] = set()
    used = 0
    # Densest first; ties go to the earlier window
    for n in sorted(range(len(windows)), key=lambda n: (-score(windows[n]), n)):
        if used + size(windows[n]) <= cap:
            chosen.add(n)
            used += size(windows[n])
    parts: list[str] = []
    for n, window in enumerate(windows):
        if n not in chosen:
            continue
        if parts or window[0] > 0:
            parts.append(GAP)
        parts.extend(lines[i] for i in window)
    return "\n".join(parts)


def _header(document: Document) -> str:
    title = " ".join((document.title or "").split()) or "dokument"
    return f"=== {ROLE_LABELS[document.role]}: {title} ({document.url}) ==="


def _body(document: Document, full: bool) -> str:
    # A line of the document that looks like a header would split it wrongly
    body = document.text if full else excerpt(document.text, CAPS[document.role])
    return re.sub(r"^===", "==", body, flags=re.MULTILINE)


def build_text(base: str, documents: Sequence[Document], *, full: bool = False) -> str:
    parts = [base]
    for document in documents:
        parts.append(f"\n{_header(document)}\n{_body(document, full)}")
    return "\n".join(parts)


def segments(input_text: str) -> list[Segment]:
    """The call's own text first, then one segment per document."""
    markers = list(MARKER.finditer(input_text))
    end = markers[0].start() if markers else len(input_text)
    found = [Segment("call", None, input_text[:end])]
    for i, marker in enumerate(markers):
        end = markers[i + 1].start() if i + 1 < len(markers) else len(input_text)
        found.append(Segment(_LABEL_ROLES[marker.group(1)], marker.group(3), input_text[marker.end() : end]))
    return found


def text_hash(input_text: str) -> str:
    return hashlib.sha256(input_text.encode("utf-8")).hexdigest()


def load_inputs(conn: Connection, only: Sequence[str] | None = None, *, full: bool = False) -> list[ExtractionInput]:
    """Every open call's model input, documents included, by call number."""
    bases = conn.execute(_BASE_SQL, {"only": list(only) if only is not None else None}).all()
    documents: dict[str, list[Document]] = {}
    seen: dict[str, set[str]] = {}
    rows = conn.execute(_DOCUMENTS_SQL, {"numbers": [row.call_number for row in bases]})
    for row in rows:
        # One content under two roles or two addresses is read once
        if row.sha256 in seen.setdefault(row.call_number, set()):
            continue
        seen[row.call_number].add(row.sha256)
        documents.setdefault(row.call_number, []).append(Document(row.role, row.url, row.title, row.text))
    inputs = []
    for row in bases:
        body = build_text(row.input_text, documents.get(row.call_number, []), full=full)
        inputs.append(ExtractionInput(row.call_number, body, text_hash(body)))
    return inputs
