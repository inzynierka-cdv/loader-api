"""How many live offers have each fact the matcher needs, per source of the offer's winning listing.

`known` counts offers that have the fact at all. `hard` counts those where it may exclude a company: stated by a
source, a page parser or a call document, not read or guessed by a model (the backend treats 'llm' and 'inferred'
as soft). Facts the matcher only ranks by have no `hard`. These numbers are the yardstick for every change to a
contract, parser or prompt: scripts/coverage_report.py prints them and keeps snapshots in ops.fact_coverage.
"""

from dataclasses import dataclass

from sqlalchemy import Connection, text

ALL = "all"


def _stated(field: str) -> str:
    """The offer's field binds: a source stated it, or the model quoted it from the regulamin or criteria
    (gold.mart_offer.ai_fields lists the fields that came from the model, and how)."""
    return f"COALESCE(o.ai_fields ->> '{field}', 'document') = 'document'"


@dataclass(frozen=True)
class Fact:
    name: str
    # SQL condition over `o` (the offer's row in gold.mart_offer) and `k` (its criteria, see _CRITERIA)
    known: str
    # The same for "may exclude a company"; None for a fact that only ranks
    hard: str | None = None
    # Columns of gold.mart_offer the conditions read: the fact is left out while one of them does not exist yet,
    # so the same code measures the database before and after a mart change
    needs: tuple[str, ...] = ()


FACTS: tuple[Fact, ...] = (
    # Anything about who may apply: company sizes, "not for companies", research bodies, local authorities...
    Fact("applicants", "k.applicants", "k.applicants_hard"),
    Fact("size", "k.size", "k.size_hard"),
    # The types of applicant (silver.beneficiary_type); hard when a source or a page parser states them
    Fact(
        "beneficiaries",
        "cardinality(o.beneficiaries) > 0",
        "cardinality(o.beneficiaries) > 0 AND o.beneficiaries_confidence IN ('source_filter', 'column', 'document')",
        ("beneficiaries", "beneficiaries_confidence"),
    ),
    Fact("region", "cardinality(o.regions) > 0", f"cardinality(o.regions) > 0 AND {_stated('regions')}"),
    Fact("pkd", "cardinality(o.pkd) > 0", f"cardinality(o.pkd) > 0 AND {_stated('pkd')}"),
    Fact(
        "amount",
        "COALESCE(o.amount_min, o.amount_max) IS NOT NULL",
        f"COALESCE(o.amount_min, o.amount_max) IS NOT NULL AND {_stated('amount')}",
    ),
    Fact("closes_at", "o.closes_at IS NOT NULL", "o.closes_at IS NOT NULL AND o.approximate_deadline IS NOT TRUE"),
    Fact("selection_mode", "o.selection_mode IS NOT NULL", "o.selection_mode IS NOT NULL", ("selection_mode",)),
    Fact("support_form", "o.support_form IS NOT NULL"),
    Fact("budget", "o.budget_pln IS NOT NULL"),
    Fact("themes", "cardinality(o.themes) > 0"),
    Fact("activity", "cardinality(o.activity_profiles) > 0"),
    # Something to read beyond the title, and the call's own page among it
    Fact("text", "COALESCE(o.description, o.page_text) IS NOT NULL"),
    Fact("own_page", "o.page_url IS NOT NULL"),
    Fact("call_code", "o.call_code IS NOT NULL", needs=("call_code",)),
    # From extraction v6: the regulamin or criteria the model read, and what it found in them
    Fact("documents", "jsonb_array_length(o.documents) > 0", needs=("documents",)),
    Fact("project_value", "k.project_value", "k.project_value_hard"),
    Fact("company_age", "k.company_age", "k.company_age_hard"),
    Fact("aid_basis", "k.aid_basis", "k.aid_basis_hard"),
    Fact("cost_types", "cardinality(o.cost_types) > 0", needs=("cost_types",)),
    Fact("areas", "jsonb_array_length(o.areas) > 0", needs=("areas",)),
)

_CRITERIA = """
    SELECT offer_id,
           bool_or(code IN ('SIZE', 'GROUP')) AS applicants,
           bool_or(code IN ('SIZE', 'GROUP') AND strictness = 'hard') AS applicants_hard,
           bool_or(code = 'SIZE') AS size,
           bool_or(code = 'SIZE' AND strictness = 'hard') AS size_hard,
           bool_or(code = 'PROJECT_VALUE') AS project_value,
           bool_or(code = 'PROJECT_VALUE' AND strictness = 'hard') AS project_value_hard,
           bool_or(code IN ('COMPANY_AGE', 'FISCAL_YEARS')) AS company_age,
           bool_or(code IN ('COMPANY_AGE', 'FISCAL_YEARS') AND strictness = 'hard') AS company_age_hard,
           bool_or(code = 'AID_BASIS') AS aid_basis,
           bool_or(code = 'AID_BASIS' AND strictness = 'hard') AS aid_basis_hard
    FROM gold.mart_criterion
    GROUP BY offer_id
"""


def _mart_columns(conn: Connection) -> set[str]:
    return set(
        conn.execute(
            text(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = 'gold.mart_offer'::regclass AND attnum > 0 AND NOT attisdropped"
            )
        ).scalars()
    )


def measure(conn: Connection) -> list[dict[str, object]]:
    """One row per (source, fact) over the offers that are not closed, plus the total as source 'all'."""
    columns = _mart_columns(conn)
    facts = [fact for fact in FACTS if set(fact.needs) <= columns]
    counts = []
    for i, fact in enumerate(facts):
        counts.append(f"count(*) FILTER (WHERE {fact.known}) AS known_{i}")
        counts.append(f"count(*) FILTER (WHERE {fact.hard}) AS hard_{i}" if fact.hard else f"NULL::bigint AS hard_{i}")
    statement = f"""
        WITH k AS ({_CRITERIA})
        SELECT COALESCE(o.source, '{ALL}') AS source, count(*) AS offers, {", ".join(counts)}
        FROM gold.mart_offer o
        LEFT JOIN k USING (offer_id)
        WHERE o.status <> 'closed'
        GROUP BY ROLLUP (o.source)
    """
    rows = []
    for row in conn.execute(text(statement)).mappings():
        for i, fact in enumerate(facts):
            rows.append(
                {
                    "source": row["source"],
                    "fact": fact.name,
                    "offers": row["offers"],
                    "known": row[f"known_{i}"],
                    "hard": row[f"hard_{i}"],
                }
            )
    return rows


def save(conn: Connection, label: str, rows: list[dict[str, object]]) -> None:
    """Keep the rows under `label`, replacing an earlier snapshot with the same label."""
    conn.execute(text("DELETE FROM ops.fact_coverage WHERE label = :label"), {"label": label})
    conn.execute(
        text(
            "INSERT INTO ops.fact_coverage (label, source, fact, offers, known, hard) "
            "VALUES (:label, :source, :fact, :offers, :known, :hard)"
        ),
        [{"label": label, **row} for row in rows],
    )


def load(conn: Connection, label: str) -> list[dict[str, object]]:
    return [
        dict(row)
        for row in conn.execute(
            text("SELECT source, fact, offers, known, hard FROM ops.fact_coverage WHERE label = :label"),
            {"label": label},
        ).mappings()
    ]
