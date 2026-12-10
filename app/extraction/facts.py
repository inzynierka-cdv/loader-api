"""Validated model output → rows of the silver fact tables, the same shapes the rules of 010 write.

Every row is soft. What the model reads off the text is confidence 'llm'; what it infers from the
description (PKD guesses, activity profiles) is 'inferred', one step lower. Gold uses either only where
no stated fact exists, and the backend never excludes a call on the model's word alone.
"""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, text

CONFIDENCE = "llm"
INFERRED = "inferred"
STRICTNESS = "soft"
ORIGIN = "llm"


@dataclass(frozen=True)
class Criterion:
    code: str
    operator: str
    value_text: str | None = None
    value_num: float | None = None
    value_num_to: float | None = None


@dataclass(frozen=True)
class Facts:
    criteria: list[Criterion] = field(default_factory=list)
    themes: list[str] = field(default_factory=list)
    pkd: list[tuple[str, str, str]] = field(default_factory=list)  # (code, polarity, confidence)
    activities: list[str] = field(default_factory=list)
    budget: tuple[float, str] | None = None  # (amount, currency) of the whole call
    institution: str | None = None


def facts_from(output: dict[str, Any]) -> Facts:
    criteria: list[Criterion] = []
    for name, code in (("sizes", "SIZE"), ("groups", "GROUP"), ("regions", "REGION")):
        if fact := output.get(name):
            criteria += [Criterion(code, "in", value) for value in fact["values"]]

    if amount := output.get("amount"):
        criteria.append(_range("AMOUNT", amount["min"], amount["max"], amount["currency"]))

    intensity = output.get("aid_intensity")
    if intensity:
        criteria.append(_range("AID_INTENSITY", intensity["min_percent"], intensity["max_percent"]))

    # As in 010: the highest aid intensity fixes the lowest own contribution when the text gives none
    if contribution := output.get("own_contribution"):
        criteria.append(Criterion("OWN_CONTRIBUTION", "gte", value_num=contribution["min_percent"]))
    elif intensity and intensity["max_percent"] is not None:
        criteria.append(Criterion("OWN_CONTRIBUTION", "gte", value_num=100 - intensity["max_percent"]))

    if form := output.get("support_form"):
        criteria.append(Criterion("SUPPORT_FORM", "eq", form["value"]))

    pkd = output.get("pkd") or {}
    return Facts(
        criteria=list(dict.fromkeys(criteria)),
        themes=list((output.get("themes") or {}).get("values", [])),
        # Stated codes first: a guess of the same code adds nothing
        pkd=[(code, "allowed", CONFIDENCE) for code in pkd.get("allowed", [])]
        + [(code, "excluded", CONFIDENCE) for code in pkd.get("excluded", [])]
        + [(code, "allowed", INFERRED) for code in (output.get("pkd_guess") or {}).get("codes", [])],
        activities=list((output.get("activity_profiles") or {}).get("values", [])),
        budget=(budget["amount"], budget["currency"]) if (budget := output.get("budget")) else None,
        institution=(output.get("institution") or {}).get("name"),
    )


def _range(code: str, low: float | None, high: float | None, unit: str | None = None) -> Criterion:
    if low is not None and high is not None:
        return Criterion(code, "between", unit, low, high)
    if low is not None:
        return Criterion(code, "gte", unit, low)
    return Criterion(code, "lte", unit, high)


def apply_facts(conn: Connection, call_number: str, facts: Facts) -> None:
    """Replace the call's model facts with these. Runs inside the caller's transaction."""
    params = {"n": call_number}
    conn.execute(text("DELETE FROM silver.criterion WHERE call_number = :n AND confidence = 'llm'"), params)
    if facts.criteria:
        conn.execute(
            text(
                "INSERT INTO silver.criterion "
                "(call_number, code, operator, value_text, value_num, value_num_to, strictness, confidence, value_origin) "
                "VALUES (:n, :code, :operator, :value_text, :value_num, :value_num_to, :strictness, :confidence, :origin)"
            ),
            [
                {
                    **params,
                    "code": c.code,
                    "operator": c.operator,
                    "value_text": c.value_text,
                    "value_num": c.value_num,
                    "value_num_to": c.value_num_to,
                    "strictness": STRICTNESS,
                    "confidence": CONFIDENCE,
                    "origin": ORIGIN,
                }
                for c in facts.criteria
            ],
        )

    # A model theme may have taken over a regex theme's row; put the regex themes back before the new ones
    conn.execute(text("DELETE FROM silver.call_theme WHERE call_number = :n AND confidence = 'llm'"), params)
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
                "INSERT INTO silver.call_theme AS t (call_number, theme_code, confidence) VALUES (:n, :theme, 'llm') "
                "ON CONFLICT (call_number, theme_code) DO UPDATE SET confidence = 'llm' "
                "WHERE silver.confidence_rank(t.confidence) > silver.confidence_rank('llm')"
            ),
            [{**params, "theme": theme} for theme in facts.themes],
        )

    conn.execute(
        text("DELETE FROM silver.call_pkd WHERE call_number = :n AND confidence IN ('llm', 'inferred')"), params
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
        budget, currency = facts.budget or (None, None)
        conn.execute(
            text(
                "INSERT INTO silver.call_llm_detail (call_number, budget, budget_currency, institution) "
                "VALUES (:n, :budget, :currency, :institution)"
            ),
            {**params, "budget": budget, "currency": currency, "institution": facts.institution},
        )
