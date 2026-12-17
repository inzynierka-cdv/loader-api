"""Read API over the gold marts: business layers read calls here, never from the database directly.

Everything is returned at once (no pagination yet). The filters are the ones the frontend panel offers; ranking and
eligibility belong to the backend, which knows the company.
"""

import re
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import Connection, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session
from sqlalchemy.types import Text

from app.db.session import get_db

router = APIRouter(prefix="/offers", tags=["offers"])

AiField = Literal[
    "institution",
    "support_form",
    "budget_pln",
    "amount",
    "regions",
    "pkd",
    "activity_profiles",
    "beneficiaries",
    "cost_types",
    "areas",
    "themes",
    "groups",
]
# How the model knows: 'document' quoted from the regulamin or criteria, 'llm' read off the listing or page,
# 'inferred' guessed from who may apply
AiKind = Literal["document", "llm", "inferred"]

SupportForm = Literal["grant", "lump_sum", "cascade_grant", "loan", "voucher", "other"]

SelectionMode = Literal["competitive", "non_competitive", "rolling"]

# A call open to the whole country (or the whole EU) matches any region filter
NATIONWIDE = ("country", "eu")

_OFFER_COLUMNS = """
    SELECT offer_id::text AS offer_id,
           call_code,
           title,
           institution,
           program,
           measure,
           description,
           {page}
           sources,
           budget_pln,
           status,
           selection_mode,
           (opens_at AT TIME ZONE 'Europe/Warsaw')::date AS opens_on,
           (closes_at AT TIME ZONE 'Europe/Warsaw')::date AS closes_on,
           approximate_deadline,
           support_form,
           amount_min,
           amount_max,
           currency,
           regions,
           regions_confidence,
           pkd,
           pkd_confidence,
           pkd_excluded,
           pkd_excluded_confidence,
           activity_profiles,
           activity_confidence,
           beneficiaries,
           beneficiaries_confidence,
           cost_types,
           cost_types_confidence,
           areas,
           areas_confidence,
           documents,
           themes,
           groups,
           url,
           for_sme,
           dla_sme_pewnosc AS for_sme_origin,
           ai_fields,
           imported_at
    FROM gold.mart_offer
"""
# The page text runs to tens of kilobytes per call: only the detail reads it
_LIST_COLUMNS = _OFFER_COLUMNS.format(page="")
_DETAIL_COLUMNS = _OFFER_COLUMNS.format(page="page_text, page_url,")

_ALIAS_SQL = text("SELECT offer_id::text FROM gold.mart_offer_alias WHERE alias_id::text = :id")
_ALIASES_SQL = text(
    """
    SELECT alias_id::text AS alias_id, offer_id::text AS offer_id
    FROM gold.mart_offer_alias
    WHERE alias_id::text = ANY(:ids)
    ORDER BY alias_id
    """
).bindparams(bindparam("ids", type_=ARRAY(Text)))

_CRITERIA_SQL = text(
    """
    SELECT offer_id::text AS offer_id, code, operator, value_text, value_num, value_num_to, strictness, confidence,
           evidence, document_url
    FROM gold.mart_criterion
    WHERE offer_id::text = ANY(:ids) AND (CAST(:codes AS text[]) IS NULL OR code = ANY(:codes))
    ORDER BY offer_id, code, operator, value_text NULLS FIRST, value_num NULLS FIRST
    """
).bindparams(bindparam("ids", type_=ARRAY(Text)), bindparam("codes", type_=ARRAY(Text)))


class CriterionOut(BaseModel):
    code: str
    operator: str
    value_text: str | None
    value_num: float | None
    value_num_to: float | None
    strictness: str | None
    confidence: str | None
    # The quote behind a model fact, and the regulamin or criteria it is in ('document')
    evidence: str | None = None
    document_url: str | None = None


class AreaOut(BaseModel):
    name: str
    # subregion, county, municipality, fst, lag, osi, zit, rural, eastern_poland, other
    kind: str
    # The TERYT code prefixes the place covers (a company's gmina is in it when one is a prefix of its code);
    # None when the name did not resolve to a unit, so the place only informs
    units: list[str] | None = None


class DocumentOut(BaseModel):
    role: Literal["regulation", "criteria"]
    title: str | None
    url: str


class OfferOut(BaseModel):
    offer_id: str
    # Official call number (FENG.01.01-IP.01-004/26) when a listing states it
    call_code: str | None = None
    title: str | None
    institution: str | None
    program: str | None
    measure: str | None
    description: str | None
    sources: list[str]
    budget_pln: float | None
    status: str
    # How applications are chosen; a non-competitive call names its applicant up front. None: not stated
    selection_mode: SelectionMode | None = None
    # Calendar days in Europe/Warsaw
    opens_on: date | None
    closes_on: date | None
    approximate_deadline: bool | None
    support_form: str | None
    amount_min: float | None
    amount_max: float | None
    currency: str | None
    regions: list[str]
    # How the value was found: 'llm' when a language model read it from the call's text (the backend's rule
    # then only warns), 'inferred' when the model guessed it from who may apply
    regions_confidence: str | None = None
    pkd: list[str]
    pkd_confidence: str | None = None
    # PKD codes the call rules out (stated in a source or quoted from the regulamin), and how that is known
    pkd_excluded: list[str] = []
    pkd_excluded_confidence: str | None = None
    # Lines of business the call is for (codes of silver.activity_profile), today the model's guess
    activity_profiles: list[str] = []
    activity_confidence: str | None = None
    # Who may apply (codes of silver.beneficiary_type: enterprise, local_authority, ngo, ...) and how it is known
    # ('source_filter': the funds portal lists the call under these types). Empty: no source says
    beneficiaries: list[str] = []
    beneficiaries_confidence: str | None = None
    # What a project's money may be spent on (codes of silver.cost_type), today read by the model
    cost_types: list[str] = []
    cost_types_confidence: str | None = None
    # Places narrower than a voivodeship where the project must be, by name; not yet resolved to TERYT units
    areas: list[AreaOut] = []
    areas_confidence: str | None = None
    # The regulamin and criteria of the call that the model read
    documents: list[DocumentOut] = []
    themes: list[str]
    groups: list[str]
    url: str | None
    for_sme: bool | None
    for_sme_origin: str | None
    # Fields whose value a language model quoted from the regulamin or criteria ('document'), read from the call's
    # text ('llm') or guessed from it ('inferred'), keyed by field name; 'amount' stands for amount_min, amount_max
    # and currency. A field missing here came from a source.
    ai_fields: dict[AiField, AiKind] = {}
    imported_at: datetime | None = None
    criteria: list[CriterionOut]


class OfferDetailOut(OfferOut):
    # Readable text of the call's own page (source call_page) and where it was fetched from
    page_text: str | None = None
    page_url: str | None = None


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _pkd_prefix(value: str) -> str:
    """'62.01' and '6201' mean the same code."""
    return re.sub(r"[^0-9A-Z]", "", value.upper())


def search_offers(
    conn: Connection,
    q: str | None = None,
    region: str | None = None,
    pkd: str | None = None,
    support_form: str | None = None,
    criteria: list[str] | None = None,
) -> list[OfferOut]:
    """Calls that are not closed, oldest id first. A call with no region or PKD data is kept by those filters."""
    conditions = ["status <> 'closed'"]
    params: dict[str, Any] = {}
    if q and q.strip():
        conditions.append("title ILIKE :q ESCAPE '\\'")
        params["q"] = f"%{_like_escape(q.strip())}%"
    if region and region.strip():
        conditions.append("(cardinality(regions) = 0 OR regions && CAST(:regions AS text[]))")
        params["regions"] = [region.strip().lower(), *NATIONWIDE]
    if pkd and _pkd_prefix(pkd):
        conditions.append(
            "(cardinality(pkd) = 0 OR EXISTS ("
            "SELECT 1 FROM unnest(pkd) AS code WHERE upper(replace(code, '.', '')) LIKE :pkd))"
        )
        params["pkd"] = f"{_pkd_prefix(pkd)}%"
    if support_form:
        conditions.append("COALESCE(support_form, 'other') = :support_form")
        params["support_form"] = support_form
    statement = text(f"{_LIST_COLUMNS} WHERE {' AND '.join(conditions)} ORDER BY offer_id")
    return _with_criteria(conn, conn.execute(statement, params).mappings().all(), criteria)


def get_offer(conn: Connection, offer_id: str, criteria: list[str] | None = None) -> OfferDetailOut | None:
    """One call by id, closed ones included: a saved or shared link must still open.

    An offer merged into another answers with that one, under its own id, so the caller can tell and update what it
    saved.
    """
    statement = text(f"{_DETAIL_COLUMNS} WHERE offer_id::text = :id")
    rows = conn.execute(statement, {"id": offer_id}).mappings().all()
    if not rows:
        merged_into = conn.execute(_ALIAS_SQL, {"id": offer_id}).scalar_one_or_none()
        if merged_into is not None:
            rows = conn.execute(statement, {"id": merged_into}).mappings().all()
    offers = _with_criteria(conn, rows, criteria, OfferDetailOut)
    return offers[0] if offers else None


def _with_criteria(conn: Connection, rows: list, codes: list[str] | None, model: type[OfferOut] = OfferOut) -> list:
    if not rows:
        return []
    by_offer: dict[str, list[CriterionOut]] = {}
    criteria_rows = conn.execute(
        _CRITERIA_SQL, {"ids": [row["offer_id"] for row in rows], "codes": codes or None}
    ).mappings()
    for row in criteria_rows:
        by_offer.setdefault(row["offer_id"], []).append(CriterionOut.model_validate(dict(row)))
    return [model(**row, criteria=by_offer.get(row["offer_id"], [])) for row in rows]


Criteria = Annotated[
    list[str] | None,
    Query(description="Only these criterion codes, e.g. criteria=SIZE&criteria=GROUP; all codes when omitted"),
]


@router.get("", response_model=list[OfferOut])
def list_offers(
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[str | None, Query(description="Part of the title, case ignored")] = None,
    region: Annotated[str | None, Query(description="Voivodeship code; nationwide calls always match")] = None,
    pkd: Annotated[str | None, Query(description="PKD code or its prefix, with or without dots")] = None,
    support_form: SupportForm | None = None,
    criteria: Criteria = None,
) -> list[OfferOut]:
    return search_offers(db.connection(), q, region, pkd, support_form, criteria)


class OfferAliasOut(BaseModel):
    alias_id: str
    offer_id: str


def get_aliases(conn: Connection, ids: list[str]) -> list[OfferAliasOut]:
    rows = conn.execute(_ALIASES_SQL, {"ids": ids}).mappings().all()
    return [OfferAliasOut(**row) for row in rows]


# Declared before /{offer_id}, which would take "aliases" for an id
@router.get("/aliases", response_model=list[OfferAliasOut])
def offer_aliases(
    db: Annotated[Session, Depends(get_db)],
    ids: Annotated[list[str], Query(description="Saved offer ids; those merged into another come back with its id")],
) -> list[OfferAliasOut]:
    return get_aliases(db.connection(), ids)


@router.get("/{offer_id}", response_model=OfferDetailOut)
def offer_detail(
    offer_id: str, db: Annotated[Session, Depends(get_db)], criteria: Criteria = None
) -> OfferDetailOut:
    offer = get_offer(db.connection(), offer_id, criteria)
    if offer is None:
        raise HTTPException(status_code=404, detail="Offer not found")
    return offer
