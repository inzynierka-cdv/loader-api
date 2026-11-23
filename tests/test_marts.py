import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Connection, text

DAY = "interval '1 day'"


@pytest.fixture
def file_id(conn: Connection) -> int:
    return conn.execute(
        text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('t', 't', :p, '1') RETURNING id"),
        {"p": str(uuid.uuid4())},
    ).scalar_one()


@pytest.fixture
def offer(conn: Connection, file_id: int) -> Callable[..., str]:
    """Insert an offer into core.nabor; dates are SQL expressions relative to now() so that the test never ages."""

    def _offer(
        zrodlo: str = "xlsx",
        od: str | None = None,
        do: str | None = None,
        url_kanoniczny: str | None = None,
        seen: str = "now()",
        instytucja_kod: str | None = None,
        instytucja_nazwa: str | None = None,
    ) -> str:
        number = f"{zrodlo}:{uuid.uuid4()}"
        conn.execute(
            text(
                f"INSERT INTO core.nabor (numer_naboru, zrodlo, url, tytul, nabor_od, nabor_do, url_kanoniczny, "
                f"ostatni_run_id, ostatnio_widziany, instytucja_kod, instytucja_nazwa, _file_id, _row_hash) "
                f"VALUES (:n, :z, 'https://example.test/x', 'Nabór', {od or 'NULL'}, {do or 'NULL'}, :u, 'r', {seen}, "
                f":k, :inst, :f, 'h')"
            ),
            {"n": number, "z": zrodlo, "u": url_kanoniczny, "k": instytucja_kod, "inst": instytucja_nazwa, "f": file_id},
        )
        return number

    return _offer


@pytest.fixture
def tender(conn: Connection, file_id: int) -> Callable[..., str]:
    def _tender(
        kraj: str | None = "PL",
        termin: str | None = "now() + interval '5 days'",
        publikacja: str = "now() - interval '2 days'",
        miejsce: str | None = None,
        zrodlo: str = "bzp",
    ) -> str:
        number = str(uuid.uuid4())
        conn.execute(
            text(
                f"INSERT INTO core.przetarg (zrodlo, numer_ogloszenia, tytul, zamawiajacy_kraj, miejsce_wykonania, "
                f"termin_skladania_ofert, data_publikacji, ostatni_run_id, ostatnio_widziany, _file_id, _row_hash) "
                f"VALUES (:z, :n, 'Przetarg', :k, CAST(:m AS text[]), {termin or 'NULL'}, {publikacja}, 'r', now(), :f, 'h')"
            ),
            {"z": zrodlo, "n": number, "k": kraj, "m": miejsce, "f": file_id},
        )
        return f"{zrodlo}:{number}"

    return _tender


def offers(conn: Connection, *ids: str) -> dict[str, object]:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW marts.mart_offers")
    rows = conn.execute(
        text("SELECT * FROM marts.mart_offers WHERE oferta_id = ANY(:ids)"), {"ids": list(ids)}
    ).mappings()
    return {row["oferta_id"]: row for row in rows}


def tenders(conn: Connection, *ids: str) -> dict[str, object]:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW marts.mart_tenders")
    rows = conn.execute(
        text("SELECT * FROM marts.mart_tenders WHERE przetarg_id = ANY(:ids)"), {"ids": list(ids)}
    ).mappings()
    return {row["przetarg_id"]: row for row in rows}


class TestOffersStatus:
    def test_status_comes_from_the_dates(self, conn: Connection, offer) -> None:
        upcoming = offer(od=f"now() + {DAY}", do="now() + interval '5 days'")
        open_ = offer(od=f"now() - {DAY}", do="now() + interval '5 days'")
        closed = offer(od="now() - interval '10 days'", do=f"now() - {DAY}")
        unknown = offer()
        found = offers(conn, upcoming, open_, closed, unknown)
        assert {key: row["status"] for key, row in found.items()} == {
            upcoming: "zapowiedziany",
            open_: "otwarty",
            closed: "zamkniety",
            unknown: "nieznany",
        }

    def test_open_ended_call_is_open_once_it_started(self, conn: Connection, offer) -> None:
        started = offer(od=f"now() - {DAY}")
        assert offers(conn, started)[started]["status"] == "otwarty"

    def test_call_with_only_an_end_is_open_until_then(self, conn: Connection, offer) -> None:
        later = offer(do="now() + interval '3 days'")
        over = offer(do=f"now() - {DAY}")
        found = offers(conn, later, over)
        assert (found[later]["status"], found[over]["status"]) == ("otwarty", "zamkniety")

    def test_calls_closed_long_ago_are_left_out(self, conn: Connection, offer) -> None:
        old = offer(od="now() - interval '200 days'", do="now() - interval '100 days'")
        recent = offer(od="now() - interval '200 days'", do="now() - interval '30 days'")
        assert set(offers(conn, old, recent)) == {recent}

    def test_stale_calls_are_flagged_not_dropped(self, conn: Connection, offer) -> None:
        stale = offer(od=f"now() - {DAY}", seen="now() - interval '40 days'")
        fresh = offer(od=f"now() - {DAY}")
        found = offers(conn, stale, fresh)
        assert (found[stale]["nieaktualny"], found[fresh]["nieaktualny"]) == (True, False)


class TestOffersDedup:
    def test_same_link_in_two_sources_is_one_offer_from_the_closer_source(self, conn: Connection, offer) -> None:
        link = f"https://example.test/{uuid.uuid4()}"
        govpl = offer("govpl", url_kanoniczny=link)
        portal = offer("portal", url_kanoniczny=link)
        found = offers(conn, govpl, portal)
        assert set(found) == {portal}
        assert found[portal]["zrodla"] == ["govpl", "portal"]

    def test_among_equal_sources_the_last_seen_wins(self, conn: Connection, offer) -> None:
        link = f"https://example.test/{uuid.uuid4()}"
        older = offer("xlsx", url_kanoniczny=link, seen="now() - interval '2 days'")
        newer = offer("xlsx", url_kanoniczny=link)
        assert set(offers(conn, older, newer)) == {newer}

    def test_offers_without_a_link_are_never_merged(self, conn: Connection, offer) -> None:
        one, two = offer("feng"), offer("feng")
        assert set(offers(conn, one, two)) == {one, two}

    def test_different_links_are_different_offers(self, conn: Connection, offer) -> None:
        one = offer("xlsx", url_kanoniczny=f"https://example.test/{uuid.uuid4()}")
        two = offer("xlsx", url_kanoniczny=f"https://example.test/{uuid.uuid4()}")
        assert set(offers(conn, one, two)) == {one, two}


class TestOffersColumns:
    def test_institution_name_comes_from_the_dictionary_when_known(self, conn: Connection, offer) -> None:
        known = offer(instytucja_kod="PARP", instytucja_nazwa="Własna nazwa")
        unknown = offer(instytucja_nazwa="Własna nazwa")
        found = offers(conn, known, unknown)
        assert found[known]["instytucja"] == "Polska Agencja Rozwoju Przedsiębiorczości"
        assert found[unknown]["instytucja"] == "Własna nazwa"


class TestTenders:
    def test_polish_buyers_and_polish_places_are_kept(self, conn: Connection, tender) -> None:
        polish = tender("PL", zrodlo="bzp")
        ted_polish = tender("POL", zrodlo="ted")
        abroad_for_poland = tender("DNK", miejsce="{POL,DEU}", zrodlo="ted")
        abroad = tender("DNK", miejsce="{DEU}", zrodlo="ted")
        found = tenders(conn, polish, ted_polish, abroad_for_poland, abroad)
        assert set(found) == {polish, ted_polish, abroad_for_poland}
        # BZP and TED spell the country differently
        assert {found[polish]["zamawiajacy_kraj"], found[ted_polish]["zamawiajacy_kraj"]} == {"PL"}

    def test_status_comes_from_the_deadline(self, conn: Connection, tender) -> None:
        open_ = tender(termin="now() + interval '2 days'")
        closed = tender(termin="now() - interval '2 days'")
        unknown = tender(termin=None)
        found = tenders(conn, open_, closed, unknown)
        assert {key: row["status"] for key, row in found.items()} == {
            open_: "otwarty",
            closed: "zamkniety",
            unknown: "nieznany",
        }

    def test_old_notices_are_left_out(self, conn: Connection, tender) -> None:
        long_closed = tender(termin="now() - interval '40 days'")
        no_deadline_and_old = tender(termin=None, publikacja="now() - interval '90 days'")
        recent_no_deadline = tender(termin=None, publikacja="now() - interval '10 days'")
        assert set(tenders(conn, long_closed, no_deadline_and_old, recent_no_deadline)) == {recent_no_deadline}

    def test_same_number_in_two_sources_stays_two_rows(self, conn: Connection, tender) -> None:
        bzp, ted = tender(zrodlo="bzp"), tender(zrodlo="ted")
        assert bzp != ted and set(tenders(conn, bzp, ted)) == {bzp, ted}


def test_refresh_concurrently_needs_the_unique_index(conn: Connection) -> None:
    for view, column in (("mart_offers", "oferta_id"), ("mart_tenders", "przetarg_id")):
        indexed = conn.execute(
            text(
                "SELECT count(*) FROM pg_indexes WHERE schemaname = 'marts' AND tablename = :v "
                "AND indexdef LIKE 'CREATE UNIQUE INDEX%' AND indexdef LIKE :c"
            ),
            {"v": view, "c": f"%({column})%"},
        ).scalar_one()
        assert indexed == 1, view

