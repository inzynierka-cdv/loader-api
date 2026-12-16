"""Facts of call pages (migration 019): what a site's reader takes from a page, kept per version of the page, and the
call's own page as the second witness to what the portal's beneficiary lists say about company size.

The pages are real (tests/fixtures/pages/funduszeunijne/, see tests/unit/test_site_funduszeunijne.py).
"""

import uuid

import pytest
from sqlalchemy import Connection, text

from tests.conftest import fixture_bytes
from tests.test_call_pages import land_page
from tests.test_portal_facets import harvest, sme, size  # noqa: F401 (harvest is a fixture)

INNOLAB = fixture_bytes("pages/funduszeunijne/214-innolab.html")  # small and medium companies
SMART = fixture_bytes("pages/funduszeunijne/smart-konsorcja.html")  # companies of every size
LOCAL_AUTHORITIES = fixture_bytes("pages/funduszeunijne/ochrona-ludnosci-fepz.html")
MUNICIPALITIES = fixture_bytes("pages/funduszeunijne/gospodarka-wodno-sciekowa-bof.html")
COMPANIES = fixture_bytes("pages/funduszeunijne/technologie-strategiczne-dolny-slask.html")  # sizes not named


def site_url() -> str:
    return f"https://www.funduszeunijne.gov.pl/nabory/test-{uuid.uuid4()}"


def page_facts(conn: Connection, url: str) -> dict[str, str]:
    rows = conn.execute(text("SELECT field, value FROM silver.v_page_fact WHERE url = :u AND ordinal = 1"), {"u": url})
    return dict(rows.all())


def call_url(conn: Connection, slug: str) -> str:
    return conn.execute(text("SELECT url FROM silver.call WHERE call_number = :n"), {"n": f"portal:{slug}"}).scalar_one()


class TestPageFacts:
    def test_a_page_of_the_site_lands_with_its_facts_and_documents(self, conn: Connection) -> None:
        url = site_url()
        land_page(conn, url, SMART)

        assert conn.execute(text("SELECT site FROM silver.call_page WHERE url = :u"), {"u": url}).scalar_one() == (
            "funduszeunijne"
        )
        found = page_facts(conn, url)
        assert found["call_code"] == "FENG.01.01-IP.01-004/26"
        assert found["budget_pln"] == "350000000"
        assert found["who_may_apply"].startswith("W naborze mogą wziąć udział przedsiębiorstwa (MŚP lub duże")
        sections = conn.execute(
            text("SELECT section FROM silver.v_page_document WHERE url = :u ORDER BY ordinal"), {"u": url}
        ).scalars().all()
        assert sections == ["criteria", "regulation", "application_form", "agreement", "links"]

    def test_a_page_elsewhere_has_no_site_and_no_facts(self, conn: Connection) -> None:
        url = f"https://example.test/nabory/{uuid.uuid4()}"
        land_page(conn, url, SMART)

        assert conn.execute(text("SELECT site FROM silver.call_page WHERE url = :u"), {"u": url}).scalar_one() is None
        assert page_facts(conn, url) == {}

    def test_a_newer_version_without_a_section_takes_its_facts_away(self, conn: Connection) -> None:
        url = site_url()
        land_page(conn, url, MUNICIPALITIES, landed_at="2031-05-01T06:00:00+00:00")
        assert page_facts(conn, url)["budget_pln"] == "877661.55"

        renamed = MUNICIPALITIES.replace("Jaka jest pula środków na nabór wniosków?".encode(), "Budżet".encode())
        land_page(conn, url, renamed, landed_at="2031-05-02T06:00:00+00:00")
        found = page_facts(conn, url)
        assert "budget" not in found and "budget_pln" not in found
        assert found["max_funding_pct"] == "95"
        # The outdated version arriving late brings nothing back
        land_page(conn, url, MUNICIPALITIES, landed_at="2031-04-30T06:00:00+00:00")
        assert "budget_pln" not in page_facts(conn, url)

    def test_a_page_the_reader_cannot_read_shows_as_drift(self, conn: Connection) -> None:
        url = site_url()
        land_page(conn, url, fixture_bytes("call_page.html"))

        missing = conn.execute(
            text("SELECT missing FROM ops.v_parser_drift WHERE url = :u ORDER BY missing"), {"u": url}
        ).scalars().all()
        assert missing == ["status", "who_may_apply"]
        assert conn.execute(text("SELECT text FROM silver.call_page WHERE url = :u"), {"u": url}).scalar_one()


class TestSecondWitness:
    """A portal list excludes for certain only when the call's page says the same."""

    def test_a_page_naming_only_public_bodies_confirms_not_for_companies(self, conn: Connection, harvest) -> None:
        harvest("662", "t-20")
        land_page(conn, call_url(conn, "t-20"), LOCAL_AUTHORITIES)

        assert size(conn, "t-20") == {("flag", "no", "hard")}

    def test_a_page_naming_companies_vetoes_not_for_companies(self, conn: Connection, harvest) -> None:
        # The portal tags 2.14 HORIZON BRIDGE as central administration; its page says small and medium companies
        harvest("661", "t-21")
        assert size(conn, "t-21") == {("flag", "no", "soft")}
        land_page(conn, call_url(conn, "t-21"), INNOLAB)

        assert size(conn, "t-21") == set()
        conflict = conn.execute(
            text("SELECT claimed_sizes, page_sizes FROM ops.v_beneficiary_conflicts WHERE call_number = 'portal:t-21'")
        ).one()
        assert conflict.claimed_sizes is None
        assert sorted(conflict.page_sizes) == ["medium", "micro", "small"]

    def test_a_page_naming_the_same_sizes_confirms_them(self, conn: Connection, harvest) -> None:
        harvest("657", "t-22")
        land_page(conn, call_url(conn, "t-22"), INNOLAB)

        assert size(conn, "t-22") == sme("hard")

    def test_a_page_naming_a_size_the_list_leaves_out_vetoes_the_list(self, conn: Connection, harvest) -> None:
        harvest("657", "t-23")
        land_page(conn, call_url(conn, "t-23"), SMART)

        assert size(conn, "t-23") == set()
        assert conn.execute(
            text("SELECT count(*) FROM ops.v_beneficiary_conflicts WHERE call_number = 'portal:t-23'")
        ).scalar_one() == 1

    def test_a_page_naming_companies_without_their_size(self, conn: Connection, harvest) -> None:
        harvest("657", "t-24", "t-25")
        harvest("697", "t-25")
        land_page(conn, call_url(conn, "t-24"), COMPANIES)
        land_page(conn, call_url(conn, "t-25"), COMPANIES)

        # Which sizes the page leaves open: small and medium stay a warning
        assert size(conn, "t-24") == sme("soft")
        # Every size claimed, companies named: nothing left to doubt
        assert size(conn, "t-25") == sme("hard") | {("in", "large", "hard")}

    def test_a_page_naming_no_company_leaves_a_list_of_sizes_a_warning(self, conn: Connection, harvest) -> None:
        # The page may be wrong or say nothing useful; telling the two apart is a guess, so the list only warns
        harvest("657", "t-26")
        land_page(conn, call_url(conn, "t-26"), MUNICIPALITIES)

        assert size(conn, "t-26") == sme("soft")

    def test_a_list_of_types_that_may_be_companies_claims_nothing(self, conn: Connection, harvest) -> None:
        # Non-public health care (maybe a company) beside local authorities: no claim, so no page contradicts it
        harvest("694", "t-28")
        harvest("662", "t-28")
        land_page(conn, call_url(conn, "t-28"), INNOLAB)

        assert size(conn, "t-28") == set()
        assert conn.execute(
            text("SELECT count(*) FROM silver.v_beneficiary_size_claim WHERE call_number = 'portal:t-28'")
        ).scalar_one() == 0


# What live pages of funduszeunijne.gov.pl say under "Kto może składać wnioski?" (14.12.2026), verbatim
@pytest.mark.parametrize(
    ("claimed", "who_may_apply", "verdict"),
    [
        # "Osobowość prawna" names no legal person: associations have it too
        (
            None,
            "Wniosek o dofinansowanie może złożyć: 1) stowarzyszenie, fundacja lub inna organizacja społeczna lub "
            "zawodowa, posiadająca osobowość prawną.",
            "confirmed",
        ),
        # Legal persons may be companies, unless they are a church's
        (
            None,
            "a)osoby prawne i jednostki organizacyjne nieposiadające osobowości prawnej, w szczególności organizacje "
            "pozarządowe, organizacje non-profit",
            "contradicted",
        ),
        (None, "• Kościoły i związki wyznaniowe oraz osoby prawne kościołów i związków wyznaniowych", "confirmed"),
        # Anyone but natural persons not in business: companies too
        (
            None,
            "• organizacje pozarządowe, • wszystkie podmioty z wyłączeniem osób fizycznych nieprowadzących działalności "
            "gospodarczej lub oświatowej.",
            "contradicted",
        ),
        # Groups a company may be part of: the list stays a warning
        (
            None,
            "• jednostki samorządu terytorialnego, • podmioty świadczące usługi publiczne w ramach realizacji "
            "obowiązków własnych jednostek samorządu terytorialnego",
            "unconfirmed",
        ),
        (None, "• Administracja publiczna • Instytucje ochrony zdrowia", "unconfirmed"),
        (None, "• Administracja publiczna, • Partnerstwa, • Służby publiczne.", "unconfirmed"),
        (
            None,
            "• jednostki samorządu terytorialnego • Towarzystwa Budownictwa Społecznego • Społeczne Inicjatywy "
            "Mieszkaniowe",
            "unconfirmed",
        ),
        # A place's name is no group
        (
            None,
            "Wspólnoty Mieszkaniowe, które posiadają siedzibę i zamierzają realizować projekt w granicach "
            "administracyjnych Gmin: Gminy Strzegom, Uzdrowiskowej Gminy Miejskiej Szczawno-Zdrój",
            "confirmed",
        ),
        (
            None,
            "W ramach przedmiotowego naboru projektów, o dofinansowanie mogą się ubiegać wyłącznie podmioty wskazane "
            "jako wnioskodawcy w porozumieniu terytorialnym będącym podstawą realizacji IIT, zawartym z: • "
            "Partnerstwem Lider Pojezierzy • OF Partnerstwa powiatu goleniowskiego",
            "confirmed",
        ),
        # Small and medium companies, and water companies of any size: the sizes are not all the companies
        (
            ["medium", "micro", "small"],
            "• Jednostki samorządu terytorialnego • Przedsiębiorstwa wodociągowo-kanalizacyjne • MŚP • Organizacje "
            "pozarządowe",
            "unconfirmed",
        ),
        (
            ["medium", "micro", "small"],
            "- mikroprzedsiębiorstwa, małe i średnie przedsiębiorstwa (MŚP), prowadzące działalność gospodarczą na "
            "terytorium Rzeczypospolitej Polskiej, - organizacje badawcze zarejestrowane na terytorium "
            "Rzeczypospolitej Polskiej",
            "confirmed",
        ),
        (["large"], "Duże przedsiębiorstwa", "confirmed"),
    ],
)
def test_what_a_page_says_to_a_list(conn: Connection, claimed: list[str] | None, who_may_apply: str, verdict: str) -> None:
    found = conn.execute(
        text("SELECT silver.page_verdict(CAST(:claimed AS text[]), :body)"), {"claimed": claimed, "body": who_may_apply}
    ).scalar_one()
    assert found == verdict


def test_the_offer_takes_budget_and_selection_mode_from_its_page(conn: Connection, harvest) -> None:
    harvest("662", "t-27")
    land_page(conn, call_url(conn, "t-27"), LOCAL_AUTHORITIES)
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")

    offer = conn.execute(
        text(
            "SELECT o.budget_pln, o.selection_mode, o.ai_fields FROM gold.mart_offer o "
            "JOIN silver.call c USING (offer_id) WHERE c.call_number = 'portal:t-27'"
        )
    ).one()
    assert offer.budget_pln == 31392000
    assert offer.selection_mode == "competitive"
    assert "budget_pln" not in offer.ai_fields
