import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Connection, text

from app.api.offers import get_offer, search_offers
from tests.test_marts import _offer_id, file_id, offer  # noqa: F401 (fixtures)

OPEN = {"od": "now() - interval '1 day'", "do": "now() + interval '30 days'"}


def _set(conn: Connection, number: str, **columns: object) -> None:
    """Change silver.call columns; the triggers derive regions, groups and criteria from them."""
    assignments = ", ".join(f"{column} = :{column}" for column in columns)
    conn.execute(
        text(f"UPDATE silver.call SET {assignments}, _row_hash = gen_random_uuid()::text WHERE call_number = :n"),
        {**columns, "n": number},
    )


def _pkd(conn: Connection, number: str, *codes: str) -> None:
    for code in codes:
        conn.execute(text("INSERT INTO silver.pkd (code) VALUES (:c) ON CONFLICT DO NOTHING"), {"c": code})
        conn.execute(
            text("INSERT INTO silver.call_pkd (call_number, pkd_code, polarity) VALUES (:n, :c, 'allowed')"),
            {"n": number, "c": code},
        )


@pytest.fixture
def refresh(conn: Connection) -> Callable[[], None]:
    def _refresh() -> None:
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_criterion")

    return _refresh


def _ids(conn: Connection, *numbers: str) -> dict[str, str]:
    return {str(_offer_id(conn, number)): number for number in numbers}


def _found(conn: Connection, numbers: dict[str, str], **filters: object) -> set[str]:
    """Which of our calls the search returns; the dev database may hold other calls too."""
    return {numbers[o.offer_id] for o in search_offers(conn, **filters) if o.offer_id in numbers}


def test_list_leaves_closed_calls_out_and_carries_the_columns(conn: Connection, offer, refresh) -> None:
    open_ = offer("portal", **OPEN)
    closed = offer("portal", od="now() - interval '10 days'", do="now() - interval '1 day'")
    _set(conn, open_, description="Opis", support_form="dotacja", for_sme=True, for_sme_origin="column",
         region="mazowieckie")
    refresh()
    numbers = _ids(conn, open_, closed)
    assert _found(conn, numbers) == {open_}

    found = next(o for o in search_offers(conn) if numbers.get(o.offer_id) == open_)
    assert (found.title, found.description, found.support_form, found.status) == ("Call", "Opis", "grant", "open")
    assert found.regions == ["mazowieckie"]
    assert found.groups == ["sme"]
    assert {c.code for c in found.criteria} >= {"SIZE", "REGION"}
    assert found.closes_on is not None
    assert found.imported_at is not None


def test_imported_at_is_the_earliest_listing_of_the_offer(conn: Connection, offer, refresh) -> None:
    link = f"https://example.test/{uuid.uuid4()}"
    govpl = offer("govpl", canonical_url=link, **OPEN)
    portal = offer("portal", canonical_url=link, **OPEN)
    conn.execute(
        text("UPDATE silver.call_change SET valid_from = valid_from - interval '10 days' WHERE call_number = :n"),
        {"n": govpl},
    )
    first = conn.execute(
        text("SELECT MIN(valid_from) FROM silver.call_change WHERE call_number = :n"), {"n": govpl}
    ).scalar_one()
    refresh()
    found = get_offer(conn, str(_offer_id(conn, portal)))
    assert found is not None
    assert found.sources == ["govpl", "portal"]
    assert found.imported_at == first


def test_selection_mode_and_call_code_are_carried(conn: Connection, offer, refresh) -> None:
    number = offer("govpl", **OPEN)
    _set(conn, number, call_type="niekonkurencyjny", call_code="FENX.02.04-IW.01-005/26")
    refresh()
    found = get_offer(conn, str(_offer_id(conn, number)))
    assert found is not None
    assert (found.selection_mode, found.call_code) == ("non_competitive", "FENX.02.04-IW.01-005/26")


def test_criteria_can_be_narrowed_to_some_codes(conn: Connection, offer, refresh) -> None:
    number = offer("portal", **OPEN)
    _set(conn, number, for_sme=True, for_sme_origin="column", region="mazowieckie")
    refresh()
    found = get_offer(conn, str(_offer_id(conn, number)), criteria=["SIZE"])
    assert found is not None
    assert {c.code for c in found.criteria} == {"SIZE"}


def test_title_filter_ignores_case_and_wildcards(conn: Connection, offer, refresh) -> None:
    digital = offer("portal", **OPEN)
    other = offer("portal", **OPEN)
    _set(conn, digital, title="Bon na CYFRYZACJĘ 100%")
    _set(conn, other, title="Pożyczka na OZE")
    refresh()
    numbers = _ids(conn, digital, other)
    assert _found(conn, numbers, q="  cyfryzację ") == {digital}
    assert _found(conn, numbers, q="100%") == {digital}
    assert _found(conn, numbers, q="%") == {digital}  # a literal percent sign, not "anything"
    assert _found(conn, numbers, q="   ") == {digital, other}


def test_region_filter_keeps_nationwide_and_unknown_regions(conn: Connection, offer, refresh) -> None:
    mazowsze = offer("portal", **OPEN)
    lublin = offer("portal", **OPEN)
    country = offer("portal", **OPEN)
    unknown = offer("portal", **OPEN)
    _set(conn, mazowsze, region="mazowieckie")
    _set(conn, lublin, region="lubelskie")
    _set(conn, country, region="Polska")
    refresh()
    numbers = _ids(conn, mazowsze, lublin, country, unknown)
    assert _found(conn, numbers, region="mazowieckie") == {mazowsze, country, unknown}


def test_pkd_filter_matches_a_prefix_with_or_without_dots(conn: Connection, offer, refresh) -> None:
    it = offer("portal", **OPEN)
    food = offer("portal", **OPEN)
    any_pkd = offer("portal", **OPEN)
    _pkd(conn, it, "62.01.Z")
    _pkd(conn, food, "10.11.Z")
    refresh()
    numbers = _ids(conn, it, food, any_pkd)
    assert _found(conn, numbers, pkd="62") == {it, any_pkd}
    assert _found(conn, numbers, pkd="6201") == {it, any_pkd}
    assert _found(conn, numbers, pkd="62.01.z") == {it, any_pkd}
    assert _found(conn, numbers, pkd="62.02") == {any_pkd}


def test_support_form_filter_counts_a_missing_form_as_other(conn: Connection, offer, refresh) -> None:
    grant = offer("portal", **OPEN)
    loan = offer("portal", **OPEN)
    missing = offer("portal", **OPEN)
    _set(conn, grant, support_form="dotacja")
    _set(conn, loan, support_form="pożyczka")
    refresh()
    numbers = _ids(conn, grant, loan, missing)
    assert _found(conn, numbers, support_form="loan") == {loan}
    assert _found(conn, numbers, support_form="other") == {missing}


def test_detail_opens_a_closed_call_and_misses_an_unknown_one(conn: Connection, offer, refresh) -> None:
    closed = offer("portal", od="now() - interval '10 days'", do="now() - interval '1 day'")
    refresh()
    found = get_offer(conn, str(_offer_id(conn, closed)))
    assert found is not None and found.status == "closed"
    assert get_offer(conn, "-1") is None


def test_detail_carries_the_page_text_and_the_guessed_line_of_business(conn: Connection, offer, refresh) -> None:
    from app.extraction.facts import apply_facts, facts_from

    number = offer("portal", **OPEN)
    apply_facts(conn, number, facts_from({
        "pkd_guess": {"codes": ["03.12.Z"]},
        "activity_profiles": {"values": ["FISHING", "AQUACULTURE"]},
        "regions": {"values": ["podlaskie"]},
    }))
    refresh()
    offer_id = str(_offer_id(conn, number))

    detail = get_offer(conn, offer_id)
    assert (detail.activity_profiles, detail.activity_confidence) == (["AQUACULTURE", "FISHING"], "inferred")
    assert (detail.pkd, detail.pkd_confidence) == (["03.12.Z"], "inferred")
    assert (detail.regions, detail.regions_confidence) == (["podlaskie"], "llm")
    assert detail.ai_fields == {"pkd": "inferred", "activity_profiles": "inferred", "regions": "llm"}
    assert detail.page_text is None  # no page landed for this call

    listed = next(o for o in search_offers(conn) if o.offer_id == offer_id)
    assert listed.activity_profiles == ["AQUACULTURE", "FISHING"]
    assert listed.ai_fields == detail.ai_fields
    assert not hasattr(listed, "page_text")  # the list never carries the page

def test_excluded_pkd_are_carried_apart_from_the_allowed_ones(conn: Connection, offer, refresh) -> None:
    from app.extraction.facts import apply_facts, facts_from

    number = offer("portal", **OPEN)
    apply_facts(conn, number, facts_from({
        "pkd": {"allowed": ["10.71.Z"], "excluded": ["01.11.Z", "03.12.Z"]},
        "pkd_guess": {"codes": ["10.72.Z"]},
    }))
    refresh()
    detail = get_offer(conn, str(_offer_id(conn, number)))
    assert (detail.pkd, detail.pkd_confidence) == (["10.71.Z"], "llm")
    # The model's guesses are always 'allowed': the excluded codes are only those stated
    assert (detail.pkd_excluded, detail.pkd_excluded_confidence) == (["01.11.Z", "03.12.Z"], "llm")
