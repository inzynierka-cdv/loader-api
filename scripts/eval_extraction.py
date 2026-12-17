"""Measure the extraction against calls labelled by hand, next to the regex rules it is meant to beat.

    # 1. A sample of current calls to label. Writes the labels file and, next to it, the model input frozen
    #    as it is today (gold_calls.inputs.jsonl); refuses to overwrite either, so labels are never lost.
    python -m scripts.eval_extraction export tests/eval/gold_calls.yaml --per-source 5

    # 2. Check the labels for typos (free), then score the regex rules already in silver (free) and the
    #    model (calls Vertex AI, costs money)
    python -m scripts.eval_extraction check tests/eval/gold_calls.yaml
    python -m scripts.eval_extraction score tests/eval/gold_calls.yaml --baseline-only
    python -m scripts.eval_extraction score tests/eval/gold_calls.yaml

A label is the truth about the call, read from its listing, its page (`url`) and its rules (regulamin,
kryteria), which bind when they disagree with the page; null is unreviewed and absent means no source says. A fact the model could
not see in its input then lowers its recall, never its precision. The fields from `selection_mode` on came
with extraction v6; an older prompt simply never states them.

The model is scored twice: on all its facts, and on those quoted from the regulamin or criteria only
('document'). These bind, so they have a gate: the backend lets them exclude a call only once their
precision and recall reach DOCUMENT_GATE on the fields that exclude.

Fields that are sets (sizes, regions...) are scored per item: a call for micro and small firms predicted
as micro only is one hit and one miss. Single values (amounts, percentages, flags) are hits when equal
within 1%. Precision says how often a stated fact is right, recall how many of the true facts were found.
Precision matters more here: a wrong fact can hide a call from a company, a missing one only leaves it
uncertain.
"""

import argparse
import json
import re
import sys
import textwrap
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, TextIO, get_args

import yaml
from sqlalchemy import text

from app.db.session import engine
from app.config import settings
from app.extraction import compact
from app.extraction.input import load_inputs as model_inputs, segments
from app.extraction.schema import (
    ActivityProfile,
    AidBasis,
    AreaKind,
    Beneficiary,
    CostType,
    Group,
    Region,
    Size,
    SupportForm,
    Theme,
)
from app.extraction.validate import validate


@dataclass(frozen=True)
class Label:
    """One labelled field: a set of items, or a single number, flag (true/false) or code."""

    name: str
    kind: str  # set | number | flag | code
    hint: str
    codes: tuple[str, ...] = ()


# Codes of the extraction schema (app/extraction/schema.py), explained for the person labelling
SELECTION_MODES = {
    "competitive": "konkurencyjny",
    "non_competitive": "niekonkurencyjny: wnioskodawca określony przed naborem",
    "rolling": "ciągły: wnioski oceniane na bieżąco, do wyczerpania środków",
}
BENEFICIARIES = {
    "enterprise": "przedsiębiorcy (wielkość w sizes)",
    "any_entity": "każdy podmiot",
    "public_service_company": "przedsiębiorstwa realizujące cele publiczne, operatorzy, przewoźnicy, wodociągi",
    "financial_institution": "instytucje finansowe",
    "business_support": "instytucje otoczenia biznesu, parki, inkubatory, ośrodki innowacji",
    "partnership": "partnerstwa, konsorcja, klastry",
    "labour_market": "instytucje rynku pracy",
    "health_care": "podmioty lecznicze, uzdrowiska",
    "education": "szkoły, przedszkola, ośrodki kształcenia",
    "culture_sport": "instytucje kultury, kluby sportowe",
    "social_economy": "ekonomia społeczna i pomoc społeczna",
    "farmer": "rolnicy, grupy producentów rolnych",
    "fisher": "rybacy",
    "research_body": "uczelnie, instytuty, organizacje badawcze",
    "local_authority": "JST, ich związki i jednostki",
    "public_body": "administracja rządowa, agencje, inne podmioty publiczne",
    "ngo": "fundacje, stowarzyszenia, LGD",
    "social_partner": "izby gospodarcze, organizacje pracodawców, związki zawodowe",
    "church": "kościoły i związki wyznaniowe",
    "individual": "osoby fizyczne, gospodarstwa domowe",
    "housing": "wspólnoty i spółdzielnie mieszkaniowe",
    "other": "inne podmioty",
}
AID_BASES = {
    "de_minimis": "pomoc de minimis",
    "gber_regional": "regionalna pomoc inwestycyjna (GBER art. 14)",
    "gber_sme": "pomoc dla MŚP: inwestycje, doradztwo, targi (GBER art. 17-20)",
    "gber_rd": "projekty badawczo-rozwojowe (GBER art. 25)",
    "gber_innovation": "innowacje w MŚP, klastry (GBER art. 27-29)",
    "gber_training": "szkolenia (GBER art. 31)",
    "gber_environment": "ochrona środowiska i energia (GBER art. 36-49)",
    "not_state_aid": "nabór bez pomocy publicznej",
    "other": "inna podstawa",
}
AREA_KINDS = {
    "subregion": "podregion",
    "county": "powiat",
    "municipality": "gmina lub miasto",
    "fst": "obszar Funduszu Sprawiedliwej Transformacji",
    "lag": "obszar LGD lub RLGD",
    "osi": "obszar strategicznej interwencji",
    "zit": "obszar ZIT lub IIT",
    "rural": "obszary wiejskie",
    "eastern_poland": "Polska Wschodnia",
    "other": "inny obszar",
}
# The schema and the labels must name the same codes
assert set(BENEFICIARIES) == set(get_args(Beneficiary)) | {"any_entity"}
assert set(AID_BASES) == set(get_args(AidBasis)) and set(AREA_KINDS) == set(get_args(AreaKind))
EXPLAINED = {"selection_mode": SELECTION_MODES, "beneficiaries": BENEFICIARIES, "aid_bases": AID_BASES,
             "area_kinds": AREA_KINDS}

LABELS = (
    Label("sizes", "set", "wielkości firm, które mogą złożyć wniosek", get_args(Size)),
    Label("groups", "set", "wnioskodawcy poza wielkością firmy", get_args(Group)),
    Label("regions", "set", "województwa realizacji projektu", get_args(Region)),
    Label("themes", "set", "tematy projektów", get_args(Theme)),
    Label("pkd_allowed", "set", 'PKD dopuszczone wprost, np. ["62.01.Z"]'),
    Label("pkd_excluded", "set", "PKD wykluczone wprost"),
    Label("pkd_guess", "set", "PKD działalności wnioskodawców z opisu, gdy kodów nie podano"),
    Label("activity_profiles", "set", "profile działalności wnioskodawców", get_args(ActivityProfile)),
    Label("amount_min", "number", "dofinansowanie jednego projektu, w walucie naboru"),
    Label("amount_max", "number", "jw."),
    Label("aid_intensity_min", "number", "poziom dofinansowania, % kosztów kwalifikowalnych"),
    Label("aid_intensity_max", "number", "jw."),
    Label("own_contribution_min", "number", "minimalny wkład własny, %"),
    Label("support_form", "code", "forma wsparcia", get_args(SupportForm)),
    Label("selection_mode", "code", "sposób wyboru projektów", tuple(SELECTION_MODES)),
    Label("beneficiaries", "set", "kto może złożyć wniosek", tuple(BENEFICIARIES)),
    Label("designated_applicant", "flag", "true: wnioskodawca wskazany z góry z nazwy"),
    Label("firms_as_final_recipients", "flag", "true: wsparcie trafia do firm przez wnioskodawcę (operatora)"),
    Label("company_age_min_months", "number", "minimalny wiek firmy w miesiącach"),
    Label("company_age_max_months", "number", "maksymalny wiek firmy w miesiącach"),
    Label("min_closed_fiscal_years", "number", "wymagana liczba zamkniętych lat obrotowych"),
    Label("eligible_cost_min", "number", "minimalne koszty kwalifikowalne projektu, w walucie naboru"),
    Label("eligible_cost_max", "number", "maksymalne koszty kwalifikowalne projektu"),
    Label("aid_bases", "set", "podstawy pomocy publicznej", tuple(AID_BASES)),
    Label("area_kinds", "set", "rodzaje obszarów węższych niż województwo", tuple(AREA_KINDS)),
    Label("areas", "set", 'jednostki węższe niż województwo, np. ["powiat bieszczadzki", "gmina Ustrzyki Dolne"]'),
    Label("consortium_required", "flag", "true: wymagane konsorcjum lub partnerstwo, false: tylko jeden wnioskodawca"),
    Label("research_partner_required", "flag", "true: w konsorcjum musi być jednostka naukowa"),
    Label("foreign_partner_required", "flag", "true: wymagany partner z innego kraju"),
    Label("rd_required", "flag", "true: projekt musi obejmować prace B+R"),
    Label("min_trl", "number", "minimalny poziom gotowości technologicznej na starcie (1-9)"),
    Label("kis_required", "flag", "true: projekt musi wpisywać się w krajową inteligentną specjalizację"),
    Label("ris_required", "flag", "true: projekt musi wpisywać się w regionalną inteligentną specjalizację"),
    Label("cost_types", "set", "rodzaje kosztów kwalifikowalnych", get_args(CostType)),
)
# Fields whose 'document' facts exclude a call, and the precision they need first (the plan's gate)
GATED_FIELDS = (
    "sizes", "beneficiaries", "regions", "pkd_allowed", "pkd_excluded", "eligible_cost_min", "eligible_cost_max",
    "company_age_min_months", "company_age_max_months", "min_closed_fiscal_years", "aid_bases",
)
MIN_CASES = 5  # distinct calls, not items in one list of codes
ABSENT = "absent"
DOCUMENT_GATE = 0.95
DOCUMENT = "document"
_BY_NAME = {label.name: label for label in LABELS}
# The matcher compares guessed PKD by division ("03"), so that is scored too; derived, not labelled
DIVISION = "pkd_guess_division"
LABELLED_FIELDS = tuple(_BY_NAME)
SET_FIELDS = tuple(label.name for label in LABELS if label.kind == "set") + (DIVISION,)
VALUE_FIELDS = tuple(label.name for label in LABELS if label.kind != "set")
# Rows of the report: the guessed divisions right after the guessed codes
FIELDS = tuple(
    name for label in LABELS for name in ((label.name, DIVISION) if label.name == "pkd_guess" else (label.name,))
)
PKD = re.compile(r"\d{2}\.\d{2}\.[A-Z]")
TOLERANCE = 0.01
# USD per million tokens of the default model (gemini-3.8-flash, global endpoint, December 2026: the price
# doubles to 1.50/7.50 on 1 January 2027). Prices change: check the Vertex AI price list and pass
# --price-in/--price-out.
PRICE_IN, PRICE_OUT = 0.75, 3.75
GROUPS = ("startup", "consortium", "research_body", "local_authority")
# What YAML cannot hold (PyYAML refuses control characters)
_UNPRINTABLE = re.compile("[^\x09\x0a\x0d\x20-\x7e\x85\xa0-퟿-�\U00010000-\U0010ffff]")


def flatten(output: dict[str, Any], only: str | None = None) -> dict[str, Any]:
    """Validated model output (app.extraction.validate) → the flat shape of a gold record.

    `only`: keep just the facts of this confidence ('document': quoted from the regulamin or criteria).
    """
    if only is not None:
        output = {name: fact for name, fact in output.items() if fact.get("confidence") == only}

    def get(name: str) -> dict[str, Any]:
        return output.get(name) or {}

    pkd, amount, intensity = get("pkd"), get("amount"), get("aid_intensity")
    beneficiaries = get("beneficiaries")
    designated, age, value = get("designated_applicant"), get("company_age"), get("project_value")
    consortium, rd, specialisation = get("consortium"), get("rd"), get("specialisation")
    areas = get("areas").get("areas") or []
    types = list(beneficiaries.get("values") or []) + (["any_entity"] if beneficiaries.get("open_to_any_entity") else [])
    return {
        "sizes": get("sizes").get("values"),
        "groups": get("groups").get("values"),
        "regions": get("regions").get("values"),
        "themes": get("themes").get("values"),
        "pkd_allowed": pkd.get("allowed") or None,
        "pkd_excluded": pkd.get("excluded") or None,
        "pkd_guess": get("pkd_guess").get("codes") or None,
        "activity_profiles": get("activity_profiles").get("values"),
        "amount_min": amount.get("min"),
        "amount_max": amount.get("max"),
        "aid_intensity_min": intensity.get("min_percent"),
        "aid_intensity_max": intensity.get("max_percent"),
        "own_contribution_min": get("own_contribution").get("min_percent"),
        "support_form": get("support_form").get("value"),
        "beneficiaries": types or None,
        "designated_applicant": designated.get("designated"),
        "firms_as_final_recipients": designated.get("firms_as_final_recipients"),
        "company_age_min_months": age.get("min_months"),
        "company_age_max_months": age.get("max_months"),
        "min_closed_fiscal_years": get("fiscal_years").get("min_closed_years"),
        "eligible_cost_min": value.get("min_eligible_cost"),
        "eligible_cost_max": value.get("max_eligible_cost"),
        "aid_bases": get("aid").get("basis"),
        "area_kinds": sorted({area["kind"] for area in areas}) or None,
        "areas": [area["name"] for area in areas] or None,
        "consortium_required": consortium.get("required"),
        "research_partner_required": consortium.get("research_partner") if consortium else None,
        "foreign_partner_required": consortium.get("foreign_partner") if consortium else None,
        "rd_required": rd.get("required"),
        "min_trl": rd.get("min_trl"),
        "kis_required": specialisation.get("kis_required"),
        "ris_required": specialisation.get("ris_required"),
        "cost_types": get("cost_types").get("values"),
    }


# What the deterministic rules of 007-010 and 016 already know about a call, in the same flat shape
_BASELINE_SQL = text(
    """
    SELECT c.call_number,
           (SELECT array_agg(DISTINCT k.value_text) FROM silver.criterion k
             WHERE k.call_number = c.call_number AND k.code = 'SIZE' AND k.operator = 'in'
               AND k.confidence NOT IN ('llm', 'document')) AS sizes,
           (SELECT array_agg(DISTINCT g.group_code) FROM silver.call_group g
             WHERE g.call_number = c.call_number AND g.group_code = ANY(:groups)) AS groups,
           (SELECT array_agg(DISTINCT r.region_code) FROM silver.call_region r
             WHERE r.call_number = c.call_number) AS regions,
           (SELECT array_agg(DISTINCT t.theme_code) FROM silver.call_theme t
             WHERE t.call_number = c.call_number AND t.confidence NOT IN ('llm', 'document')) AS themes,
           c.amount_min::float AS amount_min,
           c.amount_max::float AS amount_max,
           c.aid_intensity_min::float AS aid_intensity_min,
           c.aid_intensity_max::float AS aid_intensity_max,
           (SELECT min(k.value_num)::float FROM silver.criterion k
             WHERE k.call_number = c.call_number AND k.code = 'OWN_CONTRIBUTION'
               AND k.confidence NOT IN ('llm', 'document')) AS own_contribution_min,
           silver.support_form_code(c.support_form) AS support_form,
           silver.selection_mode(c.call_type) AS selection_mode
    FROM silver.call c
    WHERE c.call_number = ANY(:numbers)
    """
)

# Open calls with a real link (local databases keep test fixtures at example.test), stratified by source and by
# whether the model input has a regulamin or criteria: the gate for 'document' facts needs calls that have one,
# so those count twice per source.
_SAMPLE_SQL = text(
    """
    SELECT call_number, source, title, url FROM (
        SELECT i.call_number, c.source, c.title, c.url, d.has_document,
               row_number() OVER (
                   PARTITION BY c.source, d.has_document ORDER BY md5(i.call_number || :seed)
               ) AS n
        FROM silver.v_extraction_input i
        JOIN silver.call c USING (call_number)
        CROSS JOIN LATERAL (
            SELECT EXISTS (SELECT 1 FROM silver.v_call_document v WHERE v.call_number = c.call_number) AS has_document
        ) d
        WHERE c.url NOT ILIKE '%%example.test%%'
          AND (c.closes_at IS NULL OR c.closes_at > now())
    ) s
    WHERE n <= CASE WHEN has_document THEN 2 * :per_source ELSE :per_source END
    ORDER BY source, call_number
    """
)


@dataclass
class Score:
    positives: int = 0
    predictions: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        return 2 * self.tp / (2 * self.tp + self.fp + self.fn) if p is not None and r is not None else None


@dataclass
class Report:
    scores: dict[str, Score] = field(default_factory=lambda: defaultdict(Score))
    calls: int = 0
    failed: int = 0
    facts_kept: int = 0
    facts_rejected: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, expected: dict[str, Any], predicted: dict[str, Any]) -> None:
        self.calls += 1
        expected = {key: None if value == ABSENT else value for key, value in expected.items() if value is not None}
        expected, predicted = _with_divisions(expected), _with_divisions(predicted)
        for name in SET_FIELDS:
            if name not in expected:
                continue
            want, got = _set(expected.get(name)), _set(predicted.get(name))
            score = self.scores[name]
            score.positives += bool(want)
            score.predictions += bool(got)
            score.tp += len(want & got)
            score.fp += len(got - want)
            score.fn += len(want - got)
        for name in VALUE_FIELDS:
            if name not in expected:
                continue
            want, got = expected.get(name), predicted.get(name)
            score = self.scores[name]
            score.positives += want is not None
            score.predictions += got is not None
            if got is not None and want is not None and _equal(want, got):
                score.tp += 1
                continue
            if got is not None:
                score.fp += 1
            if want is not None:
                score.fn += 1


def _items(value: Any) -> list[Any]:
    """A set label as a list: one item written without brackets is a set of one."""
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _set(value: Any) -> set[str]:
    # Names of places are compared without case and extra spaces; codes are unaffected
    return {" ".join(str(item).split()).casefold() for item in _items(value)}


def _with_divisions(record: dict[str, Any]) -> dict[str, Any]:
    if "pkd_guess" not in record:
        return record
    codes = _items(record.get("pkd_guess"))
    return {**record, DIVISION: sorted({str(code)[:2] for code in codes}) if codes else None}


def _equal(want: Any, got: Any) -> bool:
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(want - got) <= TOLERANCE * max(abs(want), 1)
    return want == got


def problems(record: dict[str, Any]) -> list[str]:
    """What is wrong with one labelled call: unknown fields, codes off the list, values of the wrong type."""
    expected = record.get("expected")
    if not isinstance(expected, dict):
        return ["no expected section"]
    found = [f"unknown field {name}" for name in expected if name not in _BY_NAME]
    for name, value in expected.items():
        label = _BY_NAME.get(name)
        if label is None or value is None or value == ABSENT:
            continue
        if label.kind == "set":
            if not _items(value):
                found.append(f"{name}: use absent instead of an empty list")
            for item in _items(value):
                if label.codes and item not in label.codes:
                    found.append(f"{name}: {item!r} is not one of the codes")
                elif name.startswith("pkd") and not (isinstance(item, str) and PKD.fullmatch(item)):
                    found.append(f'{name}: {item!r} is not a PKD subclass, write it in quotes, like "62.01.Z"')
        elif label.kind == "number" and (isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0):
            found.append(f"{name}: {value!r} is not a number")
        elif label.kind == "flag" and not isinstance(value, bool):
            found.append(f"{name}: {value!r} is not true or false")
        elif label.kind == "code" and value not in label.codes:
            found.append(f"{name}: {value!r} is not one of the codes")
    return found


def _scalar(value: Any) -> str:
    # JSON strings are valid YAML double-quoted scalars, so quotes and '#' in titles stay safe
    return json.dumps(_UNPRINTABLE.sub(" ", value) if isinstance(value, str) else value, ensure_ascii=False)


def _header(rows: list[dict[str, Any]], seed: str) -> str:
    sources = Counter(row["source"] for row in rows)
    lines = [
        f"Zbiór wzorcowy ekstrakcji: {len(rows)} naborów "
        f"({', '.join(f'{source} {count}' for source, count in sorted(sources.items()))}), "
        f"próbka {seed!r} z {date.today()}.",
        "",
        "Jak etykietować:",
        "- Wpisz prawdę o naborze: z listingu, strony naboru (url) i regulaminu lub kryteriów. Przy sprzeczności",
        "  wiąże regulamin. Nie patrz na fakty pokazywane w aplikacji, żeby nie przenieść ich błędów do wzorca.",
        "- null oznacza pole niesprawdzone. Wpisz absent po sprawdzeniu, jeśli źródła milczą.",
        "- true/false tylko wtedy, gdy dokument mówi to wprost.",
        "- Kwoty w pełnych jednostkach waluty naboru (500000, nie 500 tys.), procenty jako liczby (85).",
        '- Kody PKD w cudzysłowie: "62.01.Z".',
        "- Literówki i postęp: python -m scripts.eval_extraction check <ten plik>",
        "",
        "Kody:",
    ]
    for label in LABELS:
        explained = EXPLAINED.get(label.name)
        if explained:
            lines.append(f"  {label.name}:")
            lines.extend(f"    {code}: {meaning}" for code, meaning in explained.items())
        elif label.codes:
            wrapped = textwrap.wrap(", ".join(label.codes), 96)
            lines.append(f"  {label.name}: {wrapped[0]}")
            lines.extend(f"    {line}" for line in wrapped[1:])
    return "".join(f"# {line}".rstrip() + "\n" for line in lines)


def write_labels(rows: list[dict[str, Any]], out: TextIO, seed: str) -> None:
    """The file to label: one YAML document per call, every expected field null, with a hint beside it."""
    out.write(_header(rows, seed))
    for row in rows:
        out.write("---\n")
        for key in ("call_number", "source", "title", "url"):
            out.write(f"{key}: {_scalar(row.get(key))}\n")
        out.write("notes: null  # skąd etykiety (np. regulamin, § 4 ust. 2) i wątpliwości\n")
        out.write("expected:\n")
        for label in LABELS:
            codes = f": {', '.join(label.codes)}" if label.codes and len(label.codes) <= 8 else ""
            out.write(f"  {label.name}: null  # {label.hint}{codes}\n")


def write_inputs(rows: list[dict[str, Any]], out: TextIO) -> None:
    """The model input of each call, frozen, so a later score reads the same text."""
    for row in rows:
        record = {key: row[key] for key in ("call_number", "text_hash", "input_text")}
        if "full_text" in row:
            record["full_text"] = row["full_text"]
        out.write(json.dumps(record, ensure_ascii=False) + "\n")


def inputs_path(path: str | Path) -> Path:
    return Path(path).with_suffix(".inputs.jsonl")


def export(path: str, per_source: int, seed: str) -> None:
    labels, inputs = Path(path), inputs_path(path)
    for target in (labels, inputs):
        if target.exists():
            raise SystemExit(f"{target} exists: labels are never overwritten, choose another path")
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        rows = [dict(row) for row in conn.execute(_SAMPLE_SQL, {"per_source": per_source, "seed": seed}).mappings()]
        # The model's input exactly as the extraction builds it, documents included
        numbers = [row["call_number"] for row in rows]
        texts = {i.call_number: i for i in model_inputs(conn, numbers)}
        full = {i.call_number: i.input_text for i in model_inputs(conn, numbers, full=True)}
    for row in rows:
        row["full_text"] = full[row["call_number"]]
        row["input_text"], row["text_hash"] = texts[row["call_number"]].input_text, texts[row["call_number"]].text_hash
    labels.parent.mkdir(parents=True, exist_ok=True)
    with labels.open("x", encoding="utf-8", newline="\n") as out:
        write_labels(rows, out, seed)
    with inputs.open("x", encoding="utf-8", newline="\n") as out:
        write_inputs(rows, out)
    print(f"{len(rows)} calls to label in {labels}, their model input in {inputs}", file=sys.stderr)


def load(path: str | Path) -> list[dict[str, Any]]:
    """The labelled calls. Raises ValueError listing every problem, so a typo never scores as a miss."""
    with open(path, encoding="utf-8") as handle:
        records = [record for record in yaml.safe_load_all(handle) if record]
    found = [f"{record.get('call_number')}: {problem}" for record in records for problem in problems(record)]
    numbers = Counter(record.get("call_number") for record in records)
    found.extend(f"missing or duplicate call_number: {n}" for n, count in numbers.items() if not n or count > 1)
    if found:
        raise ValueError(f"{len(found)} problems in {path}:\n" + "\n".join(found))
    return records


def load_inputs(path: str | Path, *, full: bool = False) -> dict[str, str]:
    with open(inputs_path(path), encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    if full and any("full_text" not in row for row in rows):
        print("No full sources for some calls. Using the frozen v6 excerpts for those.", file=sys.stderr)
    return {row["call_number"]: row.get("full_text", row["input_text"]) if full else row["input_text"] for row in rows}


def preview(path: str) -> None:
    """Compare characters, not tokens. No database or Vertex calls."""
    base = load_inputs(path)
    plans = [compact.prepare(body) for body in load_inputs(path, full=True).values()]
    unique = {plan.cache_key: plan for plan in plans if not plan.skip}
    before = sum(map(len, base.values()))
    after = sum(len(plan.text) for plan in plans)
    sent = sum(len(plan.text) for plan in unique.values())
    fields = Counter(name for plan in plans for name in plan.confirmed)
    print(f"{len(plans)} calls, {sum(p.skip for p in plans)} skipped, {len(unique)} unique requests, rules: {dict(fields)}")
    print(f"Input characters: v6 {before}, v7 {after}, after reuse {sent} ({1 - sent / max(1, before):.1%} fewer)")



def check(path: str) -> None:
    records = load(path)
    counts = Counter(name for record in records for name, value in record["expected"].items() if value is not None)
    print(f"{len(records)} calls, {sum(counts.values())} fields reviewed, no problems")
    for label in LABELS:
        print(f"  {label.name:<28}{counts[label.name]:4d}")


def baseline(records: list[dict[str, Any]]) -> Report:
    with engine.connect() as conn:
        rows = conn.execute(
            _BASELINE_SQL, {"numbers": [r["call_number"] for r in records], "groups": list(GROUPS)}
        ).mappings().all()
    known = {row["call_number"]: dict(row) for row in rows}
    report = Report()
    for record in records:
        report.add(record["expected"], known.get(record["call_number"], {}))
    return report


def model(records: list[dict[str, Any]], inputs: dict[str, str], *, use_compact: bool = False) -> tuple[Report, Report]:
    """The model on all its facts, and on those quoted from a document only."""
    from app.extraction.client import GeminiExtractor

    extractor = GeminiExtractor.from_settings()
    report, documents = Report(), Report()
    answers = {}
    for record in records:
        input_text = inputs[record["call_number"]]
        has_documents = len(segments(input_text)) > 1
        plan = compact.prepare(input_text) if use_compact else None
        if plan and plan.skip:
            # Score silence as a miss for every positive label, even though no API request was made.
            report.add(record["expected"], {})
            documents.add(record["expected"], {})
            continue
        if plan and plan.cache_key in answers:
            result = answers[plan.cache_key]
        else:
            result = extractor.extract(plan.text, requested=plan.requested) if plan else extractor.extract(input_text)
            if plan and result.extraction is not None:
                answers[plan.cache_key] = result
            report.input_tokens += result.input_tokens or 0
            report.output_tokens += result.output_tokens or 0
        if result.extraction is None:
            report.failed += 1
            report.add(record["expected"], {})
            if has_documents:
                documents.failed += 1
                documents.add(record["expected"], {})
            continue
        kept, rejected = plan.resolve(result.extraction) if plan else validate(result.extraction, input_text)
        report.facts_kept += len(kept)
        report.facts_rejected += len(rejected)
        report.add(record["expected"], flatten(kept))
        if has_documents:
            documents.add(record["expected"], flatten(kept, only=DOCUMENT))
        bound = sum(1 for fact in kept.values() if fact.get("confidence") == DOCUMENT)
        print(
            f"  {record['call_number']}: {len(kept)} facts ({bound} from documents), {len(rejected)} rejected",
            file=sys.stderr,
        )
    return report, documents


def gate(report: Report) -> list[str]:
    """Fields whose document facts are not yet precise enough to exclude a call."""
    failing = [f"{report.failed} failed extractions"] if report.failed else []
    for name in GATED_FIELDS:
        score = report.scores[name]
        if min(score.positives, score.predictions) < MIN_CASES:
            failing.append(f"{name} insufficient data ({score.positives} positive, {score.predictions} predicted)")
        elif score.precision is None or score.recall is None:
            failing.append(f"{name} insufficient data")
        elif score.precision < DOCUMENT_GATE or score.recall < DOCUMENT_GATE:
            failing.append(f"{name} precision {score.precision:.1%}, recall {score.recall:.1%}")
    return failing


def _pct(value: float | None) -> str:
    return "   -" if value is None else f"{100 * value:4.0f}"


def show(reports: dict[str, Report], price_in: float = PRICE_IN, price_out: float = PRICE_OUT) -> None:
    names = list(reports)
    print("field".ljust(28) + "".join(f"{n:>22}" for n in names))
    print(" " * 28 + "".join(f"{'P    R   F1  n':>22}" for _ in names))
    for name in FIELDS:
        cells = []
        for report in reports.values():
            s = report.scores[name]
            cells.append(f"{_pct(s.precision)} {_pct(s.recall)} {_pct(s.f1)} {s.tp + s.fn:3d}".rjust(22))
        print(name.ljust(28) + "".join(cells))
    for label, report in reports.items():
        # The regex costs nothing, and the document facts are a part of the model's run
        if label in ("regex", DOCUMENT):
            continue
        share = report.facts_rejected / max(1, report.facts_kept + report.facts_rejected)
        cost = (report.input_tokens * price_in + report.output_tokens * price_out) / 1e6
        print(
            f"\n{label}: {report.calls} calls, {report.failed} failed, {100 * share:.0f}% facts rejected "
            f"(quote not in text or nonsense), {report.input_tokens} in / {report.output_tokens} out tokens, "
            f"~${cost:.4f} (${cost / max(1, report.calls):.5f} per call)"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("export", help="write a sample of calls to label, and their model input")
    sample.add_argument("path", help="the labels file, e.g. tests/eval/gold_calls.yaml")
    sample.add_argument("--per-source", type=int, default=5, help="calls per source; twice that with a document")
    sample.add_argument("--seed", default="gold-v1", help="another seed gives another sample")
    commands.add_parser("preview", help="compare v6/v7 input lengths offline").add_argument("path")
    checking = commands.add_parser("check", help="check the labels for typos and count them (free)")
    checking.add_argument("path")
    score = commands.add_parser("score", help="score the regex rules and the model against the labels")
    score.add_argument("path")
    score.add_argument("--compact", action="store_true", help="evaluate v7 with shorter input and targeted questions")
    score.add_argument("--baseline-only", action="store_true", help="skip the model (no cost)")
    score.add_argument("--price-in", type=float, default=PRICE_IN, help="USD per million input tokens")
    score.add_argument("--price-out", type=float, default=PRICE_OUT, help="USD per million output tokens")
    args = parser.parse_args()

    if args.command == "preview":
        preview(args.path)
        return
    if args.command == "export":
        export(args.path, args.per_source, args.seed)
        return
    try:
        if args.command == "check":
            check(args.path)
            return
        records = [row for row in load(args.path) if any(v is not None for v in row["expected"].values())]
        if not records:
            raise ValueError("No reviewed fields. Fill in labels before scoring.")
    except ValueError as error:
        raise SystemExit(str(error)) from None
    reports = {"regex": baseline(records)}
    if not args.baseline_only:
        from app.extraction.client import PROMPT_VERSION

        everything, documents = model(records, load_inputs(args.path, full=args.compact), use_compact=args.compact)
        version = compact.VERSION if args.compact else PROMPT_VERSION
        reports[f"{settings.llm_model} {version}"] = everything
        reports[DOCUMENT] = documents
    show(reports, args.price_in, args.price_out)
    if not args.baseline_only:
        failing = gate(reports[DOCUMENT])
        print(
            f"\nDocument facts, gate {100 * DOCUMENT_GATE:.0f}% precision and recall, min {MIN_CASES} calls per field on {', '.join(GATED_FIELDS)}: "
            + ("passed" if not failing else f"not passed ({', '.join(failing)})")
        )
        if failing:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
