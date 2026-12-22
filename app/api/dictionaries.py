"""Reference data for the business layers (migration 023): TERYT units for a place picker, the regional aid a place
allows, the national smart specialisations and the cost types. Read here, never from the database directly."""

import re
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import get_db

router = APIRouter(prefix="/dictionaries", tags=["dictionaries"])

Level = Literal["voivodeship", "county", "municipality", "part"]
SIZES = ("micro", "small", "medium", "large")


class TerytUnit(BaseModel):
    code: str
    name: str
    # As GUS writes it: województwo, powiat, miasto na prawach powiatu, gmina miejska, gmina wiejska...
    kind_name: str | None
    level: Level
    voivodeship: str | None
    county: str | None


class AidIntensity(BaseModel):
    """Maximum regional aid in % of eligible costs by company size; None: no regional aid there."""

    on: date
    micro: float | None
    small: float | None
    medium: float | None
    large: float | None


class TerytDetail(TerytUnit):
    nuts3: str | None
    nuts2: str | None
    # Codes of silver.area that contain the unit (NUTS regions, EASTERN_POLAND)
    areas: list[str]
    # Only for a gmina or part of one: the map is drawn on gminy
    aid: AidIntensity | None


class Specialisation(BaseModel):
    code: str
    scheme: str
    number: int
    name: str
    valid_from: date


class CostType(BaseModel):
    code: str
    name: str


_UNIT = "SELECT code, name, kind_name, level, voivodeship, county FROM silver.v_teryt_unit"


@router.get("/teryt", response_model=list[TerytUnit])
def search_teryt(
    db: Annotated[Session, Depends(get_db)],
    q: Annotated[str, Query(min_length=2, max_length=100, description="Start of the unit's name")],
    level: Annotated[list[Level] | None, Query()] = None,
    voivodeship: Annotated[str | None, Query(description="Voivodeship name, e.g. mazowieckie")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict]:
    rows = db.execute(
        text(
            f"{_UNIT} WHERE {_fold('name')} LIKE {_fold(':q')} || '%' "
            "AND (CAST(:levels AS text[]) IS NULL OR level = ANY (CAST(:levels AS text[]))) "
            "AND (CAST(:voivodeship AS text) IS NULL OR voivodeship = lower(CAST(:voivodeship AS text))) "
            f"ORDER BY {_fold('name')} = {_fold(':q')} DESC, "
            "array_position(ARRAY['voivodeship', 'county', 'municipality', 'part'], level), name, code "
            "LIMIT :limit"
        ),
        {"q": _like(_bare_name(q)), "levels": level, "voivodeship": voivodeship, "limit": limit},
    ).mappings()
    return [dict(row) for row in rows]


@router.get("/teryt/{code}", response_model=TerytDetail)
def get_teryt(
    code: str,
    db: Annotated[Session, Depends(get_db)],
    on: Annotated[date | None, Query(description="Day of the aid map; today by default")] = None,
) -> dict:
    unit = db.execute(text(f"{_UNIT} WHERE code = :code"), {"code": code}).mappings().one_or_none()
    if unit is None:
        raise HTTPException(status_code=404, detail="No such TERYT unit in force")
    day = on or date.today()
    place = db.execute(
        text(
            "SELECT n.nuts3, left(n.nuts3, 4) AS nuts2, "
            "       (SELECT array_agg(a.code ORDER BY a.code) FROM silver.area a "
            "        WHERE silver.in_area(a.code, :code)) AS areas "
            "FROM (SELECT :code AS code) c LEFT JOIN silver.nuts_county n ON n.county = left(:code, 4)"
        ),
        {"code": code},
    ).mappings().one()
    aid = None
    if unit["level"] in ("municipality", "part"):
        values = db.execute(
            text("SELECT " + ", ".join(f"silver.aid_intensity(:code, '{size}', :on) AS {size}" for size in SIZES)),
            {"code": code, "on": day},
        ).mappings().one()
        aid = {"on": day, **{size: None if values[size] is None else float(values[size]) for size in SIZES}}
    nuts3 = place["nuts3"] if len(code) > 2 else None
    return {
        **unit,
        "nuts3": nuts3,
        "nuts2": place["nuts2"] if nuts3 else None,
        "areas": place["areas"] or [],
        "aid": aid,
    }


@router.get("/specialisations", response_model=list[Specialisation])
def specialisations(db: Annotated[Session, Depends(get_db)]) -> list[dict]:
    rows = db.execute(
        text("SELECT code, scheme, number, name, valid_from FROM silver.specialisation ORDER BY scheme, number")
    ).mappings()
    return [dict(row) for row in rows]


@router.get("/cost-types", response_model=list[CostType])
def cost_types(db: Annotated[Session, Depends(get_db)]) -> list[dict]:
    rows = db.execute(text("SELECT code, name FROM silver.cost_type ORDER BY code")).mappings()
    return [dict(row) for row in rows]


_PL = "ąćęłńóśźż"
_ASCII = "acelnoszz"


def _fold(expression: str) -> str:
    """SQL: lower case without Polish diacritics, so 'Krakow' finds Kraków (people type without them)."""
    return f"translate(lower({expression}), '{_PL}', '{_ASCII}')"


_KIND_PREFIX = re.compile(r"^(?:gmina|gm\.|miasto|m\.)\s+(?=\S)", re.IGNORECASE)


def _bare_name(value: str) -> str:
    """'Gmina Kraków' is typed as often as 'Kraków'; the register's names do not carry the kind."""
    return _KIND_PREFIX.sub("", value.strip())


def _like(value: str) -> str:
    """A name typed by a person matched as a prefix: its own % and _ are letters."""
    return value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
