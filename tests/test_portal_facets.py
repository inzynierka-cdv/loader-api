"""Facet harvesting on the funds portal: one file per beneficiary type, the calls tagged with it."""

import pytest
from sqlalchemy import Connection, text

from app.core.registry import CONTRACTS

PORTAL = CONTRACTS["portal"]

# The markup of one call in a GetNabory partial, as the portal serves it
_ITEM = """
<li class="row">
  <div class="large-18 columns">
    <div class="info" onclick="location.href='/nabory/{slug}/';"><div>FENG <strong class="small">2.{n}</strong></div></div>
    <div class="right-info">
      <h3><a href="/nabory/{slug}/" class="title">2.{n} Test call {slug} FENG.02.{n:02d}-IP.02-9{n:02d}/31</a></h3>
      <p><span class="status">Aktualny</span>
         <span class="date"><span>od</span><span> 01.06.2031</span><span>do</span><span> 30.06.2031</span></span></p>
    </div>
  </div>
</li>"""


def snapshot(*slugs: str, pages: int = 1) -> bytes:
    """A facet file as ingest lands it: the result pages of one search, one section each."""
    items = [_ITEM.format(slug=slug, n=int(slug.rsplit("-", 1)[1])) for slug in slugs]
    per_page = -(-len(items) // pages) or 1
    sections = "".join(
        f'<section data-page="{page + 1}">\n<h2 class="filter-headline">Dostępne <b>{len(items)} ogłoszeń</b></h2>'
        f'<ul id="applications-list">{"".join(items[page * per_page:(page + 1) * per_page])}</ul>\n</section>\n'
        for page in range(pages)
    )
    return f"<!doctype html>\n<html><body>\n{sections}</body></html>\n".encode()


def facet(value: str, label: str = "") -> dict[str, str]:
    return {"facet": "beneficiary", "facet_value": value, "facet_label": label}


@pytest.fixture
def harvest(conn: Connection, land):
    # The dev database keeps the real lists; the test's lists stand alone (the rollback puts them back)
    conn.execute(text("DELETE FROM silver.call_facet"))

    def _harvest(value: str, *slugs: str, landed_at: str = "2031-05-01T06:00:00+00:00", **kwargs) -> int:
        return land(PORTAL, snapshot(*slugs, **kwargs), landed_at=landed_at, meta=facet(value))

    return _harvest


def facets(conn: Connection) -> dict[str, set[str]]:
    rows = conn.execute(
        text(
            "SELECT call_number, value FROM silver.call_facet "
            "WHERE is_active AND facet = 'portal:beneficiary' AND call_number LIKE 'portal:t-%'"
        )
    ).all()
    found: dict[str, set[str]] = {}
    for call_number, value in rows:
        found.setdefault(call_number.removeprefix("portal:"), set()).add(value)
    return found


def size(conn: Connection, slug: str) -> set[tuple[str, str, str]]:
    rows = conn.execute(
        text(
            "SELECT operator, value_text, strictness FROM silver.v_beneficiary_size "
            "WHERE call_number = :call AND confidence = 'source_filter'"
        ),
        {"call": f"portal:{slug}"},
    ).all()
    return {tuple(row) for row in rows}


def sme(strictness: str) -> set[tuple[str, str, str]]:
    return {("in", "micro", strictness), ("in", "small", strictness), ("in", "medium", strictness)}


# Without the call's page a list only warns: the page confirms it (tests/test_call_page_facts.py)
SME = sme("soft")


def test_each_list_tags_its_calls_and_a_call_keeps_every_list_it_is_on(conn: Connection, harvest) -> None:
    harvest("657", "t-1", "t-2", "t-3", pages=2)
    harvest("662", "t-2", "t-4")

    assert facets(conn) == {"t-1": {"657"}, "t-2": {"657", "662"}, "t-3": {"657"}, "t-4": {"662"}}
    # The listings themselves land as before, once per call, without a size of their own
    calls = conn.execute(
        text("SELECT call_number, for_sme FROM silver.call WHERE call_number LIKE 'portal:t-%' ORDER BY 1")
    ).all()
    assert [tuple(row) for row in calls] == [
        ("portal:t-1", None), ("portal:t-2", None), ("portal:t-3", None), ("portal:t-4", None)
    ]


def test_the_types_say_what_size_of_company_may_apply(conn: Connection, harvest) -> None:
    harvest("657", "t-1", "t-2")
    harvest("697", "t-1", "t-5")
    harvest("662", "t-2", "t-3")
    harvest("706", "t-3")
    harvest("676", "t-5", "t-6")

    # Micro, small and medium plus large: every size
    assert size(conn, "t-1") == SME | {("in", "large", "soft")}
    # A local authority beside small and medium enterprises changes nothing for a company
    assert size(conn, "t-2") == SME
    # Only local authorities and NGOs: not for companies
    assert size(conn, "t-3") == {("flag", "no", "soft")}
    # Large enterprises and partnerships: a smaller company may still join a partnership
    assert size(conn, "t-5") == {("in", "large", "soft")}
    # Only partnerships: some companies can apply, others cannot; nothing is decided
    assert size(conn, "t-6") == set()


def test_a_call_missing_from_the_next_list_loses_the_type(conn: Connection, harvest) -> None:
    harvest("657", "t-1", "t-2")
    harvest("662", "t-2")
    harvest("657", "t-1", landed_at="2031-05-02T06:00:00+00:00")

    assert facets(conn) == {"t-1": {"657"}, "t-2": {"662"}}
    assert size(conn, "t-2") == {("flag", "no", "soft")}


def test_an_older_list_arriving_late_changes_nothing(conn: Connection, harvest) -> None:
    harvest("657", "t-1", landed_at="2031-05-02T06:00:00+00:00")
    harvest("657", "t-1", "t-2", landed_at="2031-05-01T06:00:00+00:00")

    assert facets(conn) == {"t-1": {"657"}}


def test_a_value_no_alias_maps_is_listed_and_decides_nothing(conn: Connection, harvest, land) -> None:
    land(PORTAL, snapshot("t-7"), landed_at="2031-05-01T06:00:00+00:00", meta=facet("99999", "Nowy typ"))
    harvest("662", "t-7")

    unmapped = conn.execute(
        text("SELECT scheme, value, label, calls FROM ops.v_unmapped_beneficiaries WHERE value = '99999'")
    ).one()
    assert tuple(unmapped) == ("portal:beneficiary", "99999", "Nowy typ", 1)
    # The unknown type could be a company: no "not for companies" from the local authority alone
    assert size(conn, "t-7") == set()
    beneficiaries = conn.execute(
        text("SELECT beneficiary FROM silver.v_call_beneficiary WHERE call_number = 'portal:t-7'")
    ).scalars().all()
    assert beneficiaries == ["local_authority"]


def test_a_file_without_a_facet_loads_its_calls_only(conn: Connection, land) -> None:
    file_id = land(PORTAL, snapshot("t-8"), landed_at="2031-05-01T06:00:00+00:00")

    assert conn.execute(text("SELECT count(*) FROM silver.call_facet WHERE _file_id = :id"), {"id": file_id}).scalar_one() == 0
    assert conn.execute(text("SELECT count(*) FROM ops.rejected_rows WHERE file_id = :id"), {"id": file_id}).scalar_one() == 0
    assert conn.execute(text("SELECT count(*) FROM silver.call WHERE _file_id = :id"), {"id": file_id}).scalar_one() == 1
