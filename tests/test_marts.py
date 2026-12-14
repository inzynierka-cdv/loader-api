import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

DAY = "interval '1 day'"


@pytest.mark.parametrize(
    ("call_type", "mode"),
    [
        ("nabór konkurencyjny", "competitive"),
        ("konkuencyjny", "competitive"),
        ("konkurs", "competitive"),
        ("nabór niekonkurencyjny", "non_competitive"),
        ("niekonkurencyjny", "non_competitive"),
        ("ciągły", "rolling"),
        # A date that slipped into the column says nothing about the mode
        ("2026-12-30", None),
        (None, None),
    ],
)
def test_selection_mode_reads_the_call_type(conn: Connection, call_type: str | None, mode: str | None) -> None:
    assert conn.execute(text("SELECT silver.selection_mode(:t)"), {"t": call_type}).scalar_one() == mode


@pytest.fixture
def file_id(conn: Connection) -> int:
    return conn.execute(
        text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('t', 't', :p, '1') RETURNING id"),
        {"p": str(uuid.uuid4())},
    ).scalar_one()


@pytest.fixture
def offer(conn: Connection, file_id: int) -> Callable[..., str]:
    """Insert an offer into silver.call; dates are SQL expressions relative to now() so that the test never ages."""

    def _offer(
        source: str = "xlsx",
        od: str | None = None,
        do: str | None = None,
        canonical_url: str | None = None,
        seen: str = "now()",
        institution_code: str | None = None,
        institution_name: str | None = None,
    ) -> str:
        number = f"{source}:{uuid.uuid4()}"
        conn.execute(
            text(
                f"INSERT INTO silver.call (call_number, source, url, title, opens_at, closes_at, canonical_url, "
                f"last_run_id, last_seen_at, institution_code, institution_name, _file_id, _row_hash) "
                f"VALUES (:n, :z, 'https://example.test/x', 'Call', {od or 'NULL'}, {do or 'NULL'}, :u, 'r', {seen}, "
                f":k, :inst, :f, 'h')"
            ),
            {"n": number, "z": source, "u": canonical_url, "k": institution_code, "inst": institution_name, "f": file_id},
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
        source: str = "bzp",
    ) -> str:
        number = str(uuid.uuid4())
        conn.execute(
            text(
                f"INSERT INTO silver.tender (source, notice_number, title, buyer_country, performance_places, "
                f"submission_deadline, published_at, last_run_id, last_seen_at, _file_id, _row_hash) "
                f"VALUES (:z, :n, 'Tender', :k, CAST(:m AS text[]), {termin or 'NULL'}, {publikacja}, 'r', now(), :f, 'h')"
            ),
            {"z": source, "n": number, "k": kraj, "m": miejsce, "f": file_id},
        )
        return f"{source}:{number}"

    return _tender


def offers(conn: Connection, *ids: str) -> dict[str, object]:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offers")
    rows = conn.execute(
        text("SELECT * FROM gold.mart_offers WHERE offer_id = ANY(:ids)"), {"ids": list(ids)}
    ).mappings()
    return {row["offer_id"]: row for row in rows}


def tenders(conn: Connection, *ids: str) -> dict[str, object]:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_tenders")
    rows = conn.execute(
        text("SELECT * FROM gold.mart_tenders WHERE tender_id = ANY(:ids)"), {"ids": list(ids)}
    ).mappings()
    return {row["tender_id"]: row for row in rows}


class TestOffersStatus:
    def test_status_comes_from_the_dates(self, conn: Connection, offer) -> None:
        upcoming = offer(od=f"now() + {DAY}", do="now() + interval '5 days'")
        open_ = offer(od=f"now() - {DAY}", do="now() + interval '5 days'")
        closed = offer(od="now() - interval '10 days'", do=f"now() - {DAY}")
        unknown = offer()
        found = offers(conn, upcoming, open_, closed, unknown)
        assert {key: row["status"] for key, row in found.items()} == {
            upcoming: "announced",
            open_: "open",
            closed: "closed",
            unknown: "unknown",
        }

    def test_open_ended_call_is_open_once_it_started(self, conn: Connection, offer) -> None:
        started = offer(od=f"now() - {DAY}")
        assert offers(conn, started)[started]["status"] == "open"

    def test_call_with_only_an_end_is_open_until_then(self, conn: Connection, offer) -> None:
        later = offer(do="now() + interval '3 days'")
        over = offer(do=f"now() - {DAY}")
        found = offers(conn, later, over)
        assert (found[later]["status"], found[over]["status"]) == ("open", "closed")

    def test_calls_closed_long_ago_are_left_out(self, conn: Connection, offer) -> None:
        old = offer(od="now() - interval '200 days'", do="now() - interval '100 days'")
        recent = offer(od="now() - interval '200 days'", do="now() - interval '30 days'")
        assert set(offers(conn, old, recent)) == {recent}

    def test_stale_calls_are_flagged_not_dropped(self, conn: Connection, offer) -> None:
        stale = offer(od=f"now() - {DAY}", seen="now() - interval '40 days'")
        fresh = offer(od=f"now() - {DAY}")
        found = offers(conn, stale, fresh)
        assert (found[stale]["stale"], found[fresh]["stale"]) == (True, False)


class TestOffersDedup:
    def test_same_link_in_two_sources_is_one_offer_from_the_closer_source(self, conn: Connection, offer) -> None:
        link = f"https://example.test/{uuid.uuid4()}"
        govpl = offer("govpl", canonical_url=link)
        portal = offer("portal", canonical_url=link)
        found = offers(conn, govpl, portal)
        assert set(found) == {portal}
        assert found[portal]["sources"] == ["govpl", "portal"]

    def test_among_equal_sources_the_last_seen_wins(self, conn: Connection, offer) -> None:
        link = f"https://example.test/{uuid.uuid4()}"
        older = offer("xlsx", canonical_url=link, seen="now() - interval '2 days'")
        newer = offer("xlsx", canonical_url=link)
        assert set(offers(conn, older, newer)) == {newer}

    def test_offers_without_a_link_are_never_merged(self, conn: Connection, offer) -> None:
        one, two = offer("feng"), offer("feng")
        assert set(offers(conn, one, two)) == {one, two}

    def test_different_links_are_different_offers(self, conn: Connection, offer) -> None:
        one = offer("xlsx", canonical_url=f"https://example.test/{uuid.uuid4()}")
        two = offer("xlsx", canonical_url=f"https://example.test/{uuid.uuid4()}")
        assert set(offers(conn, one, two)) == {one, two}


class TestOffersColumns:
    def test_institution_name_comes_from_the_dictionary_when_known(self, conn: Connection, offer) -> None:
        known = offer(institution_code="PARP", institution_name="Własna name")
        unknown = offer(institution_name="Własna name")
        found = offers(conn, known, unknown)
        assert found[known]["institution"] == "Polska Agencja Rozwoju Przedsiębiorczości"
        assert found[unknown]["institution"] == "Własna name"


class TestTenders:
    def test_polish_buyers_and_polish_places_are_kept(self, conn: Connection, tender) -> None:
        polish = tender("PL", source="bzp")
        ted_polish = tender("POL", source="ted")
        abroad_for_poland = tender("DNK", miejsce="{POL,DEU}", source="ted")
        abroad = tender("DNK", miejsce="{DEU}", source="ted")
        found = tenders(conn, polish, ted_polish, abroad_for_poland, abroad)
        assert set(found) == {polish, ted_polish, abroad_for_poland}
        # BZP and TED spell the country differently
        assert {found[polish]["buyer_country"], found[ted_polish]["buyer_country"]} == {"PL"}

    def test_status_comes_from_the_deadline(self, conn: Connection, tender) -> None:
        open_ = tender(termin="now() + interval '2 days'")
        closed = tender(termin="now() - interval '2 days'")
        unknown = tender(termin=None)
        found = tenders(conn, open_, closed, unknown)
        assert {key: row["status"] for key, row in found.items()} == {
            open_: "open",
            closed: "closed",
            unknown: "unknown",
        }

    def test_old_notices_are_left_out(self, conn: Connection, tender) -> None:
        long_closed = tender(termin="now() - interval '40 days'")
        no_deadline_and_old = tender(termin=None, publikacja="now() - interval '90 days'")
        recent_no_deadline = tender(termin=None, publikacja="now() - interval '10 days'")
        assert set(tenders(conn, long_closed, no_deadline_and_old, recent_no_deadline)) == {recent_no_deadline}

    def test_same_number_in_two_sources_stays_two_rows(self, conn: Connection, tender) -> None:
        bzp, ted = tender(source="bzp"), tender(source="ted")
        assert bzp != ted and set(tenders(conn, bzp, ted)) == {bzp, ted}


def _offer_id(conn: Connection, call_number: str) -> int:
    return conn.execute(
        text("SELECT offer_id FROM silver.call WHERE call_number = :n"), {"n": call_number}
    ).scalar_one()


def criteria(conn: Connection, *ids: str) -> list[dict]:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_criterion")
    offer_ids = [_offer_id(conn, number) for number in ids]
    rows = conn.execute(
        text(
            "SELECT * FROM gold.mart_criterion WHERE offer_id = ANY(:ids) ORDER BY code, operator, value_text"
        ),
        {"ids": offer_ids},
    ).mappings()
    return [dict(row) for row in rows]


class TestCanonicalOffer:
    def test_same_link_is_one_offer_and_the_closer_source_wins(self, conn: Connection, offer) -> None:
        link = f"https://example.test/{uuid.uuid4()}"
        govpl = offer("govpl", canonical_url=link)
        portal = offer("portal", canonical_url=link)
        assert _offer_id(conn, govpl) == _offer_id(conn, portal)
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
        row = conn.execute(
            text("SELECT source, sources FROM gold.mart_offer WHERE offer_id = :id"),
            {"id": _offer_id(conn, portal)},
        ).one()
        assert row.source == "portal"
        assert row.sources == ["govpl", "portal"]

    def test_selection_mode_and_call_code_come_from_the_listing_that_states_them(self, conn: Connection, offer) -> None:
        link = f"https://example.test/{uuid.uuid4()}"
        portal = offer("portal", canonical_url=link)
        xlsx = offer("xlsx", canonical_url=link)
        conn.execute(
            text(
                "UPDATE silver.call SET call_type = 'konkuencyjny', call_code = 'FEPK.08.01-IZ.00-001/24', "
                "_row_hash = 'stated' WHERE call_number = :n"
            ),
            {"n": xlsx},
        )
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
        row = conn.execute(
            text("SELECT source, selection_mode, call_code FROM gold.mart_offer WHERE offer_id = :id"),
            {"id": _offer_id(conn, portal)},
        ).one()
        assert row.source == "portal"
        assert (row.selection_mode, row.call_code) == ("competitive", "FEPK.08.01-IZ.00-001/24")

    def test_listings_of_one_file_that_tie_give_the_offer_the_same_winner_every_time(
        self, conn: Connection, file_id: int
    ) -> None:
        link = f"https://example.test/{uuid.uuid4()}"
        tag = uuid.uuid4()
        # Same source, same last_seen_at (one transaction): only call_number tells them apart. Without it the row
        # inserted last won, so the open one goes in last.
        for number, closes in ((f"xlsx:a-{tag}", f"now() - {DAY}"), (f"xlsx:b-{tag}", "now() + interval '5 days'")):
            conn.execute(
                text(
                    f"INSERT INTO silver.call (call_number, source, url, title, opens_at, closes_at, canonical_url, "
                    f"last_run_id, last_seen_at, _file_id, _row_hash) "
                    f"VALUES (:n, 'xlsx', :u, 'Call', now() - interval '10 days', {closes}, :u, 'r', now(), :f, 'h')"
                ),
                {"n": number, "u": link, "f": file_id},
            )
        offer_id = _offer_id(conn, f"xlsx:a-{tag}")
        assert offer_id == _offer_id(conn, f"xlsx:b-{tag}")
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
        status = conn.execute(
            text("SELECT status FROM gold.mart_offer WHERE offer_id = :id"), {"id": offer_id}
        ).scalar_one()
        assert status == "closed"

    def test_a_call_code_must_be_written_the_official_way(self, conn: Connection, offer) -> None:
        number = offer("xlsx")
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(
                text("UPDATE silver.call SET call_code = 'feng0101-ip01-00426' WHERE call_number = :n"), {"n": number}
            )

    def test_region_missing_on_the_winner_is_taken_from_the_next_source(self, conn: Connection, offer) -> None:
        link = f"https://example.test/{uuid.uuid4()}"
        portal = offer("portal", canonical_url=link)
        xlsx = offer("xlsx", canonical_url=link)
        conn.execute(
            text("UPDATE silver.call SET region = 'mazowieckie', _row_hash = 'region' WHERE call_number = :n"),
            {"n": xlsx},
        )
        found = [row for row in criteria(conn, portal, xlsx) if row["code"] == "REGION"]
        assert len(found) == 1
        assert found[0]["call_number"] == xlsx
        assert found[0]["value_text"] == "mazowieckie"
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
        regions = conn.execute(
            text("SELECT regions FROM gold.mart_offer WHERE offer_id = :id"),
            {"id": _offer_id(conn, portal)},
        ).scalar_one()
        assert regions == ["mazowieckie"]


class TestCriteria:
    def test_columns_already_on_the_listing_become_criteria(self, conn: Connection, offer) -> None:
        number = offer(od="now() - interval '1 day'", do="now() + interval '10 days'")
        conn.execute(
            text(
                "UPDATE silver.call SET region = 'mazowieckie', for_sme = true, for_sme_origin = 'column', "
                "amount_min = 1000, amount_max = 5000, support_form = 'dotacja', "
                "aid_intensity_min = 25, aid_intensity_max = 70, _row_hash = 'seed' "
                "WHERE call_number = :n"
            ),
            {"n": number},
        )
        groups = conn.execute(
            text("SELECT group_code FROM silver.call_group WHERE call_number = :n"), {"n": number}
        ).scalars()
        assert set(groups) == {"sme"}
        rows = {
            (row["code"], row["operator"], row["value_text"]): row
            for row in criteria(conn, number)
        }
        assert rows[("SIZE", "in", "micro")]["strictness"] == "hard"
        assert rows[("SIZE", "in", "small")]["confidence"] == "column"
        assert rows[("SIZE", "in", "medium")]["value_origin"] == "for_sme"
        assert rows[("REGION", "in", "mazowieckie")]["strictness"] == "hard"
        assert rows[("AMOUNT", "between", "PLN")]["value_num"] == 1000
        assert rows[("AMOUNT", "between", "PLN")]["value_num_to"] == 5000
        assert {key[1] for key in rows if key[0] == "DEADLINE"} == {"gte", "lte"}
        assert rows[("SUPPORT_FORM", "eq", "grant")]["strictness"] == "soft"
        assert rows[("AID_INTENSITY", "between", None)]["value_num"] == 25
        assert rows[("OWN_CONTRIBUTION", "gte", None)]["value_num"] == 30

    def test_a_heuristic_sme_flag_stays_a_soft_criterion(self, conn: Connection, offer) -> None:
        number = offer()
        conn.execute(
            text(
                "UPDATE silver.call SET for_sme = true, for_sme_origin = 'heuristic', _row_hash = 'soft' "
                "WHERE call_number = :n"
            ),
            {"n": number},
        )
        sizes = [row for row in criteria(conn, number) if row["code"] == "SIZE"]
        assert {row["value_text"] for row in sizes} == {"micro", "small", "medium"}
        assert {row["strictness"] for row in sizes} == {"soft"}

    def test_a_code_nobody_stated_is_absent(self, conn: Connection, offer) -> None:
        number = offer(od="now() - interval '1 day'", do="now() + interval '5 days'")
        codes = {row["code"] for row in criteria(conn, number)}
        assert "DEADLINE" in codes
        assert "DE_MINIMIS" not in codes
        assert "SIZE" not in codes
        assert "PKD" not in codes

    def test_form_template_becomes_one_checklist_row(self, conn: Connection, offer) -> None:
        number = offer()
        conn.execute(
            text(
                "INSERT INTO silver.document (call_number, section, title, doc_type, current_url, download_status, "
                "first_seen_at, last_seen_at, _row_hash) "
                "VALUES (:n, 'documents', 'Wzór wniosku o dofinansowanie', 'application_template', "
                "'https://example.test/wzor', 'ok', now(), now(), 'd')"
            ),
            {"n": number},
        )
        conn.execute(
            text(
                "INSERT INTO silver.document_version (call_number, section, title, sha256, url, gcs_path, valid_from) "
                "VALUES (:n, 'documents', 'Wzór wniosku o dofinansowanie', :sha, "
                "'https://example.test/wzor', 'gs://bucket/wzor', now())"
            ),
            {"n": number, "sha": "a" * 64},
        )
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_checklist")
        row = conn.execute(
            text(
                "SELECT code, requirement_title, mandatory FROM gold.mart_checklist "
                "WHERE offer_id = :id"
            ),
            {"id": _offer_id(conn, number)},
        ).one()
        assert (row.code, row.requirement_title, row.mandatory) == (
            "attachment",
            "The application template is attached",
            True,
        )


class TestOfferHistory:
    def test_a_changed_hash_closes_the_open_episode(self, conn: Connection, offer) -> None:
        number = offer()
        conn.execute(
            text("UPDATE silver.call SET title = 'Call 2', _row_hash = 'h2' WHERE call_number = :n"),
            {"n": number},
        )
        conn.execute(
            text("UPDATE silver.call SET last_seen_at = now() WHERE call_number = :n"),
            {"n": number},
        )
        episodes = conn.execute(
            text(
                "SELECT title, _row_hash, valid_to IS NULL AS open FROM silver.call_change "
                "WHERE call_number = :n ORDER BY valid_from"
            ),
            {"n": number},
        ).all()
        assert [(row.title, row._row_hash, row.open) for row in episodes] == [
            ("Call", "h", False),
            ("Call 2", "h2", True),
        ]
        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer_history")
        historic = conn.execute(
            text(
                "SELECT count(*) FROM gold.mart_offer_history "
                "WHERE offer_id = :id AND call_number = :n"
            ),
            {"id": _offer_id(conn, number), "n": number},
        ).scalar_one()
        assert historic == 2


def test_refresh_concurrently_needs_the_unique_index(conn: Connection) -> None:
    for view, column in (
        ("mart_offers", "offer_id"),
        ("mart_tenders", "tender_id"),
        ("mart_offer", "offer_id"),
        ("mart_criterion", "offer_id"),
        ("mart_checklist", "offer_id"),
        ("mart_offer_history", "call_number"),
    ):
        indexed = conn.execute(
            text(
                "SELECT count(*) FROM pg_indexes WHERE schemaname = 'gold' AND tablename = :v "
                "AND indexdef LIKE 'CREATE UNIQUE INDEX%' AND indexdef LIKE :c"
            ),
            {"v": view, "c": f"%({column}%"},
        ).scalar_one()
        assert indexed == 1, view

