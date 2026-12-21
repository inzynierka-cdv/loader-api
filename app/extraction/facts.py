"""Validated model output → rows of the silver fact tables, the same shapes the rules of 010 write.

How sure a row is comes from app.extraction.validate, field by field:
  * 'document': the quote is in the call's regulamin or criteria. The rules of the call bind, so the criterion is
    hard; the backend still gates such facts behind its evaluation flag;
  * 'llm': read off the listing or the page. Soft: gold uses it only where no stated fact exists, and the backend
    never excludes a call on it;
  * 'inferred': guessed from the description (PKD guesses, activity profiles), one step lower.
Every model row carries its quote and, from a document, the document's address, so the app can show why.
"""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, text

CONFIDENCE = "llm"
DOCUMENT = "document"
INFERRED = "inferred"
ORIGIN = "llm"
MODEL_CONFIDENCES = (DOCUMENT, CONFIDENCE)


@dataclass(frozen=True)
class Criterion:
    code: str
    operator: str
    value_text: str | None = None
    value_num: float | None = None
    value_num_to: float | None = None
    confidence: str = CONFIDENCE
    evidence: str | None = None
    document_url: str | None = None

    @property
    def strictness(self) -> str:
        return "hard" if self.confidence == DOCUMENT else "soft"


@dataclass(frozen=True)
class Tagged:
    """A value of a set (a theme, a beneficiary, a cost type, a place) with where it was read."""

    value: Any
    confidence: str = CONFIDENCE
    evidence: str | None = None
    document_url: str | None = None


@dataclass(frozen=True)
class Facts:
    criteria: list[Criterion] = field(default_factory=list)
    themes: list[Tagged] = field(default_factory=list)
    pkd: list[tuple[str, str, str]] = field(default_factory=list)  # (code, polarity, confidence)
    activities: list[str] = field(default_factory=list)
    budget: tuple[float, str, str] | None = None  # (amount, currency, confidence) of the whole call
    institution: tuple[str, str] | None = None  # (name, confidence)
    # Beneficiary type; value is (type, sizes or None)
    beneficiaries: list[Tagged] = field(default_factory=list)
    cost_types: list[Tagged] = field(default_factory=list)
    areas: list[Tagged] = field(default_factory=list)  # value is (name, kind)


def _source(fact: dict[str, Any]) -> dict[str, Any]:
    confidence = fact.get("confidence") or CONFIDENCE
    return {
        "confidence": confidence if confidence in MODEL_CONFIDENCES else CONFIDENCE,
        "evidence": fact.get("evidence"),
        "document_url": fact.get("document_url") if confidence == DOCUMENT else None,
    }


def facts_from(output: dict[str, Any]) -> Facts:
    criteria: list[Criterion] = []

    def add(code: str, operator: str, fact: dict[str, Any], value_text=None, value_num=None, value_num_to=None):
        criteria.append(Criterion(code, operator, value_text, value_num, value_num_to, **_source(fact)))

    def add_range(code: str, fact: dict[str, Any], low, high, unit=None):
        if low is not None and high is not None:
            add(code, "between", fact, unit, low, high)
        elif low is not None:
            add(code, "gte", fact, unit, low)
        elif high is not None:
            add(code, "lte", fact, unit, high)

    for name, code in (("sizes", "SIZE"), ("groups", "GROUP"), ("regions", "REGION")):
        if fact := output.get(name):
            for value in fact["values"]:
                add(code, "in", fact, value)

    if amount := output.get("amount"):
        add_range("AMOUNT", amount, amount["min"], amount["max"], amount["currency"])

    intensity = output.get("aid_intensity")
    if intensity:
        add_range("AID_INTENSITY", intensity, intensity["min_percent"], intensity["max_percent"])

    # As in 010: the highest aid intensity fixes the lowest own contribution when the text gives none
    if contribution := output.get("own_contribution"):
        add("OWN_CONTRIBUTION", "gte", contribution, value_num=contribution["min_percent"])
    elif intensity and intensity["max_percent"] is not None and intensity.get("method") != "chapters":
        add("OWN_CONTRIBUTION", "gte", intensity, value_num=100 - intensity["max_percent"])

    if form := output.get("support_form"):
        add("SUPPORT_FORM", "eq", form, form["value"])

    if (designated := output.get("designated_applicant")) and designated["designated"]:
        grantees = designated.get("firms_as_final_recipients")
        add("DESIGNATED_APPLICANT", "flag", designated, "with_final_recipients" if grantees else "designated")

    if age := output.get("company_age"):
        add_range("COMPANY_AGE", age, age["min_months"], age["max_months"], "months")

    if years := output.get("fiscal_years"):
        add("FISCAL_YEARS", "gte", years, value_num=years["min_closed_years"])

    if value := output.get("project_value"):
        add_range("PROJECT_VALUE", value, value["min_eligible_cost"], value["max_eligible_cost"], value["currency"])

    if aid := output.get("aid"):
        for basis in aid["basis"]:
            add("AID_BASIS", "in", aid, basis)

    if by_size := output.get("intensity_by_size"):
        for size in ("micro", "small", "medium", "large"):
            if by_size[size] is not None:
                add("AID_INTENSITY_SIZE", "lte", by_size, size, by_size[size])

    if specialisation := output.get("specialisation"):
        for key, scheme in (("kis_required", "KIS"), ("ris_required", "RIS")):
            if specialisation[key]:
                add("SPECIALISATION", "in", specialisation, scheme)

    if (consortium := output.get("consortium")) and consortium["required"]:
        add("CONSORTIUM", "flag", consortium, "required", consortium["min_partners"])
        for key, partner in (("research_partner", "research_body"), ("foreign_partner", "foreign")):
            if consortium[key]:
                add("CONSORTIUM_PARTNER", "in", consortium, partner)

    if (rd := output.get("rd")) and rd["required"]:
        add("RD", "flag", rd, "required", rd["min_trl"])

    if timing := output.get("project_timing"):
        if timing["end_by"]:
            add("PROJECT_END", "lte", timing, timing["end_by"])
        if timing["start_after_application"]:
            add("PROJECT_START", "flag", timing, "after_application")

    pkd = output.get("pkd") or {}
    pkd_confidence = _source(pkd)["confidence"] if pkd else CONFIDENCE
    themes = output.get("themes")

    beneficiaries: list[Tagged] = []
    if fact := output.get("beneficiaries"):
        sizes_fact = output.get("sizes")
        # The sizes travel with the companies only when both are as sure: a size off the page must not bind
        same = sizes_fact and _source(sizes_fact)["confidence"] == _source(fact)["confidence"]
        sizes = sizes_fact["values"] if same else None
        types = list(fact["values"]) + (["any_entity"] if fact.get("open_to_any_entity") else [])
        beneficiaries = [
            Tagged((kind, sizes if kind == "enterprise" else None), **_source(fact)) for kind in dict.fromkeys(types)
        ]

    cost_types = output.get("cost_types")
    areas = output.get("areas")
    budget = output.get("budget")
    institution = output.get("institution")
    return Facts(
        criteria=list(dict.fromkeys(criteria)),
        themes=[Tagged(theme, **_source(themes)) for theme in themes["values"]] if themes else [],
        # Stated codes first: a guess of the same code adds nothing
        pkd=[(code, "allowed", pkd_confidence) for code in pkd.get("allowed", [])]
        + [(code, "excluded", pkd_confidence) for code in pkd.get("excluded", [])]
        + [(code, "allowed", INFERRED) for code in (output.get("pkd_guess") or {}).get("codes", [])],
        activities=list((output.get("activity_profiles") or {}).get("values", [])),
        budget=(budget["amount"], budget["currency"], _source(budget)["confidence"]) if budget else None,
        institution=(institution["name"], _source(institution)["confidence"]) if institution else None,
        beneficiaries=beneficiaries,
        cost_types=[Tagged(code, **_source(cost_types)) for code in cost_types["values"]] if cost_types else [],
        areas=[Tagged((area["name"], area["kind"]), **_source(areas)) for area in areas["areas"]] if areas else [],
    )


def apply_facts(conn: Connection, call_number: str, facts: Facts) -> None:
    """Replace the call's model facts with these. Runs inside the caller's transaction."""
    params = {"n": call_number}
    conn.execute(
        text(
            "DELETE FROM silver.criterion WHERE call_number = :n "
            "AND confidence IN ('llm', 'document') AND value_origin = :origin"
        ),
        {**params, "origin": ORIGIN},
    )
    if facts.criteria:
        conn.execute(
            text(
                "INSERT INTO silver.criterion (call_number, code, operator, value_text, value_num, value_num_to, "
                "strictness, confidence, value_origin, evidence, document_url) "
                "VALUES (:n, :code, :operator, :value_text, :value_num, :value_num_to, :strictness, :confidence, "
                ":origin, :evidence, :document_url) "
                "ON CONFLICT DO NOTHING"
            ),
            [
                {
                    **params,
                    "code": c.code,
                    "operator": c.operator,
                    "value_text": c.value_text,
                    "value_num": c.value_num,
                    "value_num_to": c.value_num_to,
                    "strictness": c.strictness,
                    "confidence": c.confidence,
                    "origin": ORIGIN,
                    "evidence": c.evidence,
                    "document_url": c.document_url,
                }
                for c in facts.criteria
            ],
        )

    # A model theme may have taken over a regex theme's row; put the regex themes back before the new ones
    conn.execute(
        text("DELETE FROM silver.call_theme WHERE call_number = :n AND confidence IN ('llm', 'document')"), params
    )
    conn.execute(
        text(
            "INSERT INTO silver.call_theme (call_number, theme_code, confidence) "
            "SELECT c.call_number, code, 'heuristic' "
            "FROM silver.call c, silver.theme_codes(c.title, c.description, c.program, c.measure, c.area) AS code "
            "WHERE c.call_number = :n "
            "ON CONFLICT (call_number, theme_code) DO NOTHING"
        ),
        params,
    )
    if facts.themes:
        conn.execute(
            text(
                "INSERT INTO silver.call_theme AS t (call_number, theme_code, confidence) "
                "VALUES (:n, :theme, :confidence) "
                "ON CONFLICT (call_number, theme_code) DO UPDATE SET confidence = EXCLUDED.confidence "
                "WHERE silver.confidence_rank(t.confidence) > silver.confidence_rank(EXCLUDED.confidence)"
            ),
            [{**params, "theme": theme.value, "confidence": theme.confidence} for theme in facts.themes],
        )

    conn.execute(
        text(
            "DELETE FROM silver.call_pkd WHERE call_number = :n AND confidence IN ('llm', 'inferred', 'document')"
        ),
        params,
    )
    if facts.pkd:
        # silver.pkd has no names yet: a code the model found is enough to exist
        conn.execute(
            text("INSERT INTO silver.pkd (code) VALUES (:code) ON CONFLICT DO NOTHING"),
            [{"code": code} for code in dict.fromkeys(code for code, _, _ in facts.pkd)],
        )
        conn.execute(
            text(
                "INSERT INTO silver.call_pkd (call_number, pkd_code, polarity, confidence) "
                "VALUES (:n, :code, :polarity, :confidence) ON CONFLICT DO NOTHING"
            ),
            [
                {**params, "code": code, "polarity": polarity, "confidence": confidence}
                for code, polarity, confidence in facts.pkd
            ],
        )

    conn.execute(
        text("DELETE FROM silver.call_activity WHERE call_number = :n AND confidence = 'inferred'"), params
    )
    if facts.activities:
        conn.execute(
            text(
                "INSERT INTO silver.call_activity (call_number, profile_code, confidence) "
                "VALUES (:n, :profile, 'inferred') ON CONFLICT DO NOTHING"
            ),
            [{**params, "profile": profile} for profile in facts.activities],
        )

    conn.execute(text("DELETE FROM silver.call_llm_detail WHERE call_number = :n"), params)
    if facts.budget or facts.institution:
        budget, currency, budget_confidence = facts.budget or (None, None, None)
        institution, institution_confidence = facts.institution or (None, None)
        conn.execute(
            text(
                "INSERT INTO silver.call_llm_detail (call_number, budget, budget_currency, institution, "
                "budget_confidence, institution_confidence) "
                "VALUES (:n, :budget, :currency, :institution, :budget_confidence, :institution_confidence)"
            ),
            {
                **params,
                "budget": budget,
                "currency": currency,
                "institution": institution,
                "budget_confidence": budget_confidence,
                "institution_confidence": institution_confidence,
            },
        )

    _replace(
        conn,
        call_number,
        "call_extracted_beneficiary",
        ("beneficiary", "sizes"),
        [(item, item.value) for item in facts.beneficiaries],
    )
    _replace(conn, call_number, "call_cost_type", ("cost_type",), [(item, (item.value,)) for item in facts.cost_types])
    _replace(conn, call_number, "call_area", ("name", "kind"), [(item, item.value) for item in facts.areas])


def _replace(
    conn: Connection, call_number: str, table: str, columns: tuple[str, ...], rows: list[tuple[Tagged, tuple]]
) -> None:
    """Tables only the model writes: its rows for the call are all of them."""
    conn.execute(text(f"DELETE FROM silver.{table} WHERE call_number = :n"), {"n": call_number})
    if not rows:
        return
    names = ", ".join(columns)
    values = ", ".join(f":{column}" for column in columns)
    conn.execute(
        text(
            f"INSERT INTO silver.{table} (call_number, {names}, confidence, evidence, document_url) "
            f"VALUES (:n, {values}, :confidence, :evidence, :document_url) ON CONFLICT DO NOTHING"
        ),
        [
            {
                "n": call_number,
                **dict(zip(columns, value, strict=True)),
                "confidence": item.confidence,
                "evidence": item.evidence,
                "document_url": item.document_url,
            }
            for item, value in rows
        ],
    )
