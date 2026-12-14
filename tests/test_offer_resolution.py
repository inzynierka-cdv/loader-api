"""Entity resolution on the dev database, inside the test's transaction.

The listings mirror calls seen in the sources (the FENG schedule, the national table, the funds portal), moved to
2031 so that the dev data never offers a second candidate.
"""

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Connection, text

from app.api.offers import OfferAliasOut, get_aliases, get_offer
from app.core.offer_resolution import resolve_offers

PARP = "Polska Agencja Rozwoju Przedsiębiorczości"
NCBR = "Narodowe Centrum Badań i Rozwoju"
BGK = "Bank Gospodarstwa Krajowego"


@pytest.fixture
def file_id(conn: Connection) -> int:
    return conn.execute(
        text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('t', 't', :p, '1') RETURNING id"),
        {"p": str(uuid.uuid4())},
    ).scalar_one()


@pytest.fixture
def listing(conn: Connection, file_id: int) -> Callable[..., str]:
    def _listing(
        source: str,
        program: str | None = None,
        measure: str | None = None,
        institution: str | None = None,
        opens: str | None = None,
        closes: str | None = None,
        code: str | None = None,
        link: str | None = None,
        region: str | None = None,
        title: str = "Nabór",
        approximate: bool = False,
    ) -> str:
        number = f"{source}:{uuid.uuid4()}"
        conn.execute(
            text(
                "INSERT INTO silver.call (call_number, source, url, title, program, measure, institution_name, region, "
                "opens_at, closes_at, approximate_deadline, call_code, canonical_url, last_run_id, last_seen_at, "
                "_file_id, _row_hash) "
                "VALUES (:n, :source, :url, :title, :program, :measure, :institution, :region, "
                "CAST(:opens AS timestamptz), CAST(:closes AS timestamptz), :approximate, :code, :link, 'r', now(), "
                ":f, 'h')"
            ),
            {
                "n": number,
                "source": source,
                "url": link or f"https://example.test/{uuid.uuid4()}",
                "title": title,
                "program": program,
                "measure": measure,
                "institution": institution,
                "region": region,
                "opens": opens,
                "closes": closes,
                "approximate": approximate,
                "code": code,
                "link": link,
                "f": file_id,
            },
        )
        return number

    return _listing


def offer_of(conn: Connection, number: str) -> int:
    return conn.execute(text("SELECT offer_id FROM silver.call WHERE call_number = :n"), {"n": number}).scalar_one()


def new_link() -> str:
    return f"https://example.test/{uuid.uuid4()}"


@pytest.mark.parametrize(
    ("measure", "code", "action"),
    [
        ("Działanie 02.06", None, "2.6"),
        ("2.33 Kredyt na wytwarzanie produktów podwójnego zastosowania", None, "2.33"),
        ("Działanie 1.1 Ścieżka SMART", None, "1.1"),
        ("Działanie 13.01", None, "13.1"),
        ("1.10", None, "1.10"),
        # The call number wins over the column
        ("8.4", "FEPK.08.05-IZ.00-001/24", "8.5"),
        ("ciągły", None, None),
        ("1.234", None, None),
        ("2026-05-12", None, None),
    ],
)
def test_the_action_is_read_from_the_number_or_the_measure(
    conn: Connection, measure: str, code: str | None, action: str | None
) -> None:
    found = conn.execute(text("SELECT silver.action_code(:m, :c)"), {"m": measure, "c": code}).scalar_one()
    assert found == action


@pytest.mark.parametrize(
    ("program", "code", "region", "programme"),
    [
        ("2.priorytet FENG Środowisko sprzyjające innowacjom", None, None, "FENG"),
        ("FEnIKS", None, None, "FENX"),
        ("Fundusze Europejskie na Infrastrukturę, Klimat i Środowisko", None, None, "FENX"),
        ("FER", "FEDR.03.01-IW.22-005/26", None, "FEDR"),
        ("FER", None, None, "FEDR"),
        ("Regional programmes", None, "podkarpackie", "RP:podkarpackie"),
        ("Regional programmes", "FEPK.08.05-IZ.00-001/24", None, "RP:podkarpackie"),
        # "RP" alone needs exactly one voivodeship
        ("RP", None, None, None),
        ("Fundusze Europejskie dla Pomorza 2021-2027", None, None, "RP:pomorskie"),
        ("Fundusze Europejskie dla Pomorza Zachodniego 2021-2027", None, None, "RP:zachodniopomorskie"),
        ("Fundusze Europejskie dla Kujaw i Pomorza 2021-2027", None, None, "RP:kujawsko-pomorskie"),
        # NFOŚiGW's own programmes are not compared by attributes
        ("Transformacja energetyczna", None, None, None),
        (None, None, None, None),
    ],
)
def test_the_programme_is_read_from_the_number_or_the_name(
    conn: Connection, program: str | None, code: str | None, region: str | None, programme: str | None
) -> None:
    found = conn.execute(
        text("SELECT silver.programme_key(:p, :c, :r)"), {"p": program, "c": code, "r": region}
    ).scalar_one()
    assert found == programme


def test_an_institution_compares_without_the_schedules_remarks(conn: Connection) -> None:
    keys = conn.execute(
        text("SELECT silver.institution_key(:a), silver.institution_key(:b)"),
        {"a": "Fundacja na rzecz Nauki Polskiej (Beneficjent projektu grantowego)", "b": "Fundacja na rzecz Nauki Polskiej"},
    ).one()
    assert keys[0] == keys[1] == "fundacja na rzecz nauki polskiej"


def test_a_call_in_the_schedule_and_the_table_becomes_one_offer(conn: Connection, listing) -> None:
    schedule = listing(
        "feng",
        program="2.priorytet FENG Środowisko sprzyjające innowacjom",
        measure="2.33 Kredyt na wytwarzanie produktów podwójnego zastosowania",
        institution=BGK,
        opens="2031-10-28",
        closes="2032-01-28",
    )
    table = listing("xlsx", program="FENG", measure="2.33", institution=BGK, opens="2031-10-28", closes="2032-01-28")
    assert offer_of(conn, schedule) != offer_of(conn, table)

    resolve_offers(conn)

    assert offer_of(conn, schedule) == offer_of(conn, table)


def test_a_portal_call_without_an_institution_joins_the_schedule_row(conn: Connection, listing) -> None:
    schedule = listing(
        "feng",
        program="1.priorytet FENG Wsparcie dla przedsiębiorców",
        measure="Działanie 1.1 Ścieżka SMART",
        institution=NCBR,
        opens="2031-12-01",
        closes="2032-01-29",
        title="Nabór dla konsorcjów.",
    )
    portal = listing(
        "portal", program="FENG", measure="1.1", code="FENG.01.01-IP.01-904/31", opens="2031-12-01", closes="2032-01-29"
    )

    resolve_offers(conn)

    assert offer_of(conn, schedule) == offer_of(conn, portal)


def test_rounds_of_one_action_with_other_dates_stay_apart(conn: Connection, listing) -> None:
    single = listing("xlsx", program="FENG", measure="1.1", institution=PARP, opens="2031-10-28", closes="2031-12-29")
    consortia = listing(
        "portal", program="FENG", measure="1.1", code="FENG.01.01-IP.01-905/31", opens="2031-12-01", closes="2032-01-29"
    )

    resolve_offers(conn)

    assert offer_of(conn, single) != offer_of(conn, consortia)


@pytest.mark.parametrize(("closes", "merged"), [("2032-03-13", True), ("2032-03-14", False)])
def test_deadlines_may_differ_by_three_days(conn: Connection, listing, closes: str, merged: bool) -> None:
    schedule = listing("feng", program="FENG", measure="2.5", institution=PARP, closes="2032-03-10")
    table = listing("xlsx", program="FENG", measure="2.5", institution=PARP, closes=closes)

    resolve_offers(conn)

    assert (offer_of(conn, schedule) == offer_of(conn, table)) is merged


def test_two_candidates_in_one_source_merge_nothing(conn: Connection, listing) -> None:
    dates = {"opens": "2031-09-01", "closes": "2031-10-14"}
    schedule = listing("feng", program="FENG", measure="2.17", institution=PARP, **dates)
    first = listing("xlsx", program="FENG", measure="2.17", institution=PARP, **dates)
    second = listing("xlsx", program="FENG", measure="2.17", institution=PARP, **dates)

    resolve_offers(conn)

    assert len({offer_of(conn, schedule), offer_of(conn, first), offer_of(conn, second)}) == 3


def test_calls_of_two_institutions_stay_apart(conn: Connection, listing) -> None:
    dates = {"opens": "2031-04-04", "closes": "2031-04-30"}
    parp = listing("feng", program="FENG", measure="5.1", institution=PARP, **dates)
    ncbr = listing("xlsx", program="FENG", measure="5.1", institution=NCBR, **dates)

    resolve_offers(conn)

    assert offer_of(conn, parp) != offer_of(conn, ncbr)


def test_a_deadline_given_as_a_quarter_is_not_matched(conn: Connection, listing) -> None:
    schedule = listing("feng", program="FENG", measure="2.8", institution=PARP, opens="2031-10-01", closes="2031-12-31")
    table = listing(
        "xlsx", program="FENG", measure="2.8", institution=PARP, opens="2031-10-01", closes="2031-12-31", approximate=True
    )

    resolve_offers(conn)

    assert offer_of(conn, schedule) != offer_of(conn, table)


def test_a_regional_call_matches_only_in_its_voivodeship(conn: Connection, listing) -> None:
    dates = {"opens": "2031-11-18", "closes": "2031-12-30"}
    portal = listing(
        "portal", program="RP", measure="8.5", title="8.5 Usługi społeczne, Fundusze Europejskie dla Lubelskiego", **dates
    )
    same_region = listing("xlsx", program="Regional programmes", measure="8.5", region="lubelskie", **dates)
    other_region = listing("xlsx", program="Regional programmes", measure="8.5", region="podkarpackie", **dates)

    resolve_offers(conn)

    assert offer_of(conn, portal) == offer_of(conn, same_region)
    assert offer_of(conn, other_region) != offer_of(conn, portal)


def test_listings_with_two_call_numbers_never_share_an_offer(conn: Connection, listing) -> None:
    link = new_link()
    first = listing("xlsx", code="FENG.02.05-IP.02-901/31", link=link)
    second = listing("portal", code="FENG.02.05-IP.02-902/31", link=link)
    assert offer_of(conn, first) != offer_of(conn, second)

    resolve_offers(conn)

    assert offer_of(conn, first) != offer_of(conn, second)


def test_a_new_listing_with_a_known_number_or_link_joins_its_offer_at_once(conn: Connection, listing) -> None:
    link = new_link()
    by_code = listing("portal", code="FENG.02.05-IP.02-903/31")
    by_link = listing("xlsx", link=link)

    assert offer_of(conn, listing("xlsx", code="FENG.02.05-IP.02-903/31")) == offer_of(conn, by_code)
    assert offer_of(conn, listing("feng", link=link)) == offer_of(conn, by_link)


def test_an_upsert_of_a_known_listing_keeps_its_offer_and_makes_none(conn: Connection, listing) -> None:
    number = listing("xlsx", link=new_link())
    before = offer_of(conn, number)
    offers = conn.execute(text("SELECT count(*) FROM silver.offer")).scalar_one()

    # Like the loader's upsert: BEFORE INSERT fires for the proposed row before the conflict turns it into an update
    conn.execute(
        text(
            "INSERT INTO silver.call (call_number, source, url, title, last_run_id, last_seen_at, _file_id, _row_hash) "
            "SELECT call_number, source, url, 'Nowy tytuł', last_run_id, now(), _file_id, 'h2' "
            "FROM silver.call WHERE call_number = :n "
            "ON CONFLICT (call_number) DO UPDATE SET title = EXCLUDED.title, _row_hash = EXCLUDED._row_hash"
        ),
        {"n": number},
    )

    assert offer_of(conn, number) == before
    assert conn.execute(text("SELECT count(*) FROM silver.offer")).scalar_one() == offers


def test_the_older_offer_stays_and_the_other_answers_as_its_alias(conn: Connection, listing) -> None:
    dates = {"opens": "2031-02-16", "closes": "2031-03-10"}
    older = listing("feng", program="FENG", measure="2.2", institution="Fundacja na rzecz Nauki Polskiej", **dates)
    newer = listing("xlsx", program="FENG", measure="2.2", institution="Fundacja na rzecz Nauki Polskiej", **dates)
    kept, merged = offer_of(conn, older), offer_of(conn, newer)
    assert kept < merged

    result = resolve_offers(conn)

    assert offer_of(conn, newer) == kept
    assert result["offers_merged"] >= 1
    alias = conn.execute(text("SELECT offer_id FROM silver.offer_alias WHERE alias_id = :id"), {"id": merged})
    assert alias.scalar_one() == kept
    assert conn.execute(text("SELECT 1 FROM silver.offer WHERE offer_id = :id"), {"id": merged}).first() is None

    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer_alias")
    found = get_offer(conn, str(merged))
    assert found is not None
    assert found.offer_id == str(kept)
    assert get_aliases(conn, [str(merged), str(kept)]) == [OfferAliasOut(alias_id=str(merged), offer_id=str(kept))]


def test_an_alias_follows_its_offer_into_a_later_merge(conn: Connection, listing) -> None:
    dates = {"opens": "2031-05-04", "closes": "2031-06-18"}
    # The portal listing is the oldest but does not match yet: its deadline is a month later
    portal = listing("portal", program="FENG", measure="2.25", opens="2031-05-04", closes="2031-07-18")
    schedule = listing("feng", program="FENG", measure="2.25", institution=PARP, **dates)
    table = listing("xlsx", program="FENG", measure="2.25", institution=PARP, **dates)
    oldest, middle, newest = offer_of(conn, portal), offer_of(conn, schedule), offer_of(conn, table)
    resolve_offers(conn)
    assert offer_of(conn, table) == middle

    # A corrected deadline; the listing keeps its offer until resolution moves it
    conn.execute(text("UPDATE silver.call SET closes_at = '2031-06-18' WHERE call_number = :n"), {"n": portal})
    assert offer_of(conn, portal) == oldest
    resolve_offers(conn)

    assert {offer_of(conn, n) for n in (portal, schedule, table)} == {oldest}
    aliases = conn.execute(
        text("SELECT alias_id, offer_id FROM silver.offer_alias WHERE alias_id = ANY(:ids)"), {"ids": [middle, newest]}
    ).all()
    assert sorted(tuple(row) for row in aliases) == [(middle, oldest), (newest, oldest)]


def test_moving_a_listing_leaves_its_facts_alone(conn: Connection, listing) -> None:
    number = listing("xlsx", link=new_link())
    # A fact the trigger owns and would rebuild (and drop: the listing has no size) if it ran
    conn.execute(
        text(
            "INSERT INTO silver.criterion (call_number, code, operator, value_text, strictness, confidence, value_origin) "
            "VALUES (:n, 'SIZE', 'in', 'micro', 'hard', 'column', 'test')"
        ),
        {"n": number},
    )
    facts = text("SELECT count(*) FROM silver.criterion WHERE call_number = :n AND value_origin = 'test'")
    other = conn.execute(
        text(
            "INSERT INTO silver.offer (title, url, first_seen_at, last_seen_at) "
            "VALUES ('Inna', 'https://example.test', now(), now()) RETURNING offer_id"
        )
    ).scalar_one()

    conn.execute(text("UPDATE silver.call SET offer_id = :o WHERE call_number = :n"), {"o": other, "n": number})
    assert offer_of(conn, number) == other
    assert conn.execute(facts, {"n": number}).scalar_one() == 1

    # Any other change still rebuilds the facts
    conn.execute(text("UPDATE silver.call SET title = 'Inny tytuł' WHERE call_number = :n"), {"n": number})
    assert conn.execute(facts, {"n": number}).scalar_one() == 0
    assert offer_of(conn, number) == other
