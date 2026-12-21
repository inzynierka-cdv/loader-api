"""LLM extraction against the real database, with a fake model (migration 011, app/extraction).

The handler tests commit: the handler runs on its own connections and takes a session lock. They create
their own calls, run the handler only for those (`only=`), and delete everything they made.
"""

import uuid
from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import Connection, text

from app.db.session import engine
from app.extraction.client import ExtractionResult, ExtractorMisconfigured, TransientError
from app.extraction.facts import apply_facts, facts_from
from app.extraction.schema import CallExtraction
from app.handlers import extract_calls as handler

DESCRIPTION = (
    "Nabór dla mikro, małych i średnich przedsiębiorstw z województwa mazowieckiego. "
    "Dofinansowanie od 100 000 zł do 500 000 zł na projekt. Projekty z zakresu cyfryzacji."
)


def answer(**facts) -> CallExtraction:
    fields = {name: None for name in CallExtraction.model_fields}
    return CallExtraction.model_validate({**fields, **facts})


GOOD = answer(
    sizes={"values": ["micro", "small", "medium"], "evidence": "mikro, małych i średnich przedsiębiorstw"},
    regions={"values": ["mazowieckie"], "evidence": "z województwa mazowieckiego"},
    amount={"min": 100000, "max": 500000, "currency": "PLN", "evidence": "od 100 000 zł do 500 000 zł"},
    themes={"values": ["DIGITALISATION"], "evidence": "z zakresu cyfryzacji"},
    pkd={"allowed": ["62.01.Z"], "excluded": [], "evidence": "na Księżycu"},  # not in the text: rejected
)


class FakeExtractor:
    model = "fake-model"

    def __init__(self, *outcomes: ExtractionResult | Exception) -> None:
        self.outcomes = list(outcomes)
        self.texts: list[str] = []

    def extract(self, text: str, *, requested=None, chapters=False) -> ExtractionResult:
        self.texts.append(text)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


SUCCESS = ExtractionResult("SUCCESS", extraction=GOOD, input_tokens=1000, output_tokens=200)


@pytest.fixture
def committed_calls() -> Iterator[Callable[..., str]]:
    """Calls committed to the dev database, removed afterwards with everything derived from them."""
    numbers: list[str] = []
    with engine.begin() as conn:
        file_id = conn.execute(
            text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('t', 't', :p, '1') RETURNING id"),
            {"p": str(uuid.uuid4())},
        ).scalar_one()

    def _call(description: str = DESCRIPTION) -> str:
        number = f"xlsx:{uuid.uuid4()}"
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO silver.call (call_number, source, url, title, description, last_run_id, last_seen_at, "
                    "_file_id, _row_hash) VALUES (:n, 'xlsx', :u, 'Bon na cyfryzację', :d, 'r', now(), :f, 'h')"
                ),
                {"n": number, "u": f"https://example.test/{uuid.uuid4()}", "d": description, "f": file_id},
            )
        numbers.append(number)
        return number

    last_run = _last_run_id()
    yield _call
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM silver.call_change WHERE call_number = ANY(:n)"), {"n": numbers})
        # Each call made its own offer: it has no number or link another listing shares
        offers = conn.execute(
            text("DELETE FROM silver.call WHERE call_number = ANY(:n) RETURNING offer_id"), {"n": numbers}
        ).scalars().all()
        if offers:
            conn.execute(text("DELETE FROM silver.offer WHERE offer_id = ANY(:o)"), {"o": offers})
        conn.execute(text("DELETE FROM ops.files WHERE id = :id"), {"id": file_id})
        conn.execute(text("DELETE FROM ops.runs WHERE id > :id AND kind = 'extract_calls'"), {"id": last_run})


def _last_run_id() -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT coalesce(max(id), 0) FROM ops.runs")).scalar_one()


def criteria(number: str) -> set[tuple]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT code, operator, value_text, value_num::float, value_num_to::float, strictness, confidence "
                "FROM silver.criterion WHERE call_number = :n"
            ),
            {"n": number},
        )
        return set(map(tuple, rows))


def extractions(number: str) -> list:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT status, output, rejected, error FROM silver.call_extraction WHERE call_number = :n ORDER BY id"),
            {"n": number},
        ).all()


class TestHandler:
    def test_chapter_facts_keep_the_section_but_stay_soft(self, committed_calls, monkeypatch):
        from app.extraction.chapters import Answer, VERSION
        from app.extraction.input import Document, ExtractionInput, build_text, text_hash

        number = committed_calls()
        quote = "Minimalny wkład własny wynosi 15%."
        body = build_text(DESCRIPTION, [Document("regulation", "https://example.test/a.pdf",
                                                "R", "§ 4 Finansowanie\n" + quote)], full=True)
        monkeypatch.setattr(handler.settings, "extract_chapters", True)
        monkeypatch.setattr(handler, "load_inputs", lambda *a, **kw: [ExtractionInput(number, body, text_hash(body))])
        response = Answer(**answer(own_contribution={"min_percent": 15, "evidence": quote}).model_dump(),
                          uncertain_fields=["fiscal_years"])
        fake = FakeExtractor(ExtractionResult("SUCCESS", extraction=response))
        result = handler.extract_calls(extractor=fake, only=[number])
        assert result["prompt_version"] == VERSION and len(fake.texts) == 1
        [(status, output, rejected, error)] = extractions(number)
        assert status == "SUCCESS" and error is None
        assert output["own_contribution"]["section"] == "§ 4 Finansowanie"
        assert rejected[0]["reason"] == "uncertain_context"
        assert ("OWN_CONTRIBUTION", "gte", None, 15, None, "soft", "llm") in criteria(number)
        assert handler.extract_calls(extractor=fake, only=[number])["succeeded"] == 0

    def test_facts_with_a_quote_land_in_silver_as_soft_llm_criteria(self, committed_calls) -> None:
        number = committed_calls()
        fake = FakeExtractor(SUCCESS)

        result = handler.extract_calls(extractor=fake, only=[number])

        assert result["status"] == "SUCCESS"
        assert (result["succeeded"], result["failed"], result["facts_rejected"]) == (1, 0, 1)
        assert (result["input_tokens"], result["output_tokens"]) == (1000, 200)
        assert DESCRIPTION in fake.texts[0]
        llm = {c for c in criteria(number) if c[6] == "llm"}
        assert llm == {
            ("SIZE", "in", "micro", None, None, "soft", "llm"),
            ("SIZE", "in", "small", None, None, "soft", "llm"),
            ("SIZE", "in", "medium", None, None, "soft", "llm"),
            ("REGION", "in", "mazowieckie", None, None, "soft", "llm"),
            ("AMOUNT", "between", "PLN", 100000.0, 500000.0, "soft", "llm"),
        }
        [(status, output, rejected, error)] = extractions(number)
        assert (status, error) == ("SUCCESS", None)
        assert "pkd" not in output
        assert [r["field"] for r in rejected] == ["pkd"]

    def test_the_same_text_is_never_read_twice(self, committed_calls) -> None:
        number = committed_calls()
        handler.extract_calls(extractor=FakeExtractor(SUCCESS), only=[number])
        fake = FakeExtractor(SUCCESS)

        result = handler.extract_calls(extractor=fake, only=[number])

        assert fake.texts == []
        assert result["succeeded"] == 0

    def test_compact_reuses_identical_sources_and_restores_a_reverted_answer(self, committed_calls, monkeypatch):
        from app.extraction.input import ExtractionInput, text_hash

        monkeypatch.setattr(handler.settings, "extract_compact", True)
        numbers = [committed_calls(), committed_calls()]
        body = DESCRIPTION

        def inputs(conn, only, *, full):
            assert full
            return [ExtractionInput(n, body, text_hash(body)) for n in only]

        monkeypatch.setattr(handler, "load_inputs", inputs)
        fake = FakeExtractor(SUCCESS)
        result = handler.extract_calls(extractor=fake, only=numbers)
        assert len(fake.texts) == 1 and result["reused"] == 1 and result["input_tokens"] == 1000
        assert criteria(numbers[0]) == criteria(numbers[1])
        before = criteria(numbers[0])
        body = "Zmieniony regulamin"
        handler.extract_calls(extractor=FakeExtractor(ExtractionResult("SUCCESS", extraction=answer())), only=numbers[:1])
        assert criteria(numbers[0]) != before
        body = DESCRIPTION
        result = handler.extract_calls(extractor=fake, only=numbers[:1])
        assert result["reused"] == 1 and result["input_tokens"] == 0
        assert criteria(numbers[0]) == before
        assert handler.extract_calls(extractor=fake, only=numbers)["succeeded"] == 0

    def test_a_new_listing_row_keeps_the_model_facts(self, committed_calls) -> None:
        number = committed_calls()
        handler.extract_calls(extractor=FakeExtractor(SUCCESS), only=[number])
        before = {c for c in criteria(number) if c[6] == "llm"}

        # The trigger rebuilds the rule criteria on every update of the call
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE silver.call SET for_sme = true, for_sme_origin = 'column' WHERE call_number = :n"),
                {"n": number},
            )

        after = criteria(number)
        assert {c for c in after if c[6] == "llm"} == before
        # The same size stated by a column and by the model: both rows, gold picks the column
        assert ("SIZE", "in", "micro", None, None, "hard", "column") in after

    def test_a_failed_answer_keeps_the_last_good_facts(self, committed_calls) -> None:
        number = committed_calls()
        handler.extract_calls(extractor=FakeExtractor(SUCCESS), only=[number])
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE silver.call SET description = description || ' Zmiana.' WHERE call_number = :n"),
                {"n": number},
            )

        result = handler.extract_calls(
            extractor=FakeExtractor(ExtractionResult("FAILED", error="stop_reason: refusal")), only=[number]
        )

        assert result["failed"] == 1
        assert [row.status for row in extractions(number)] == ["SUCCESS", "FAILED"]
        assert any(c[6] == "llm" for c in criteria(number))

    def test_an_unavailable_service_stops_the_run_and_stores_nothing(self, committed_calls) -> None:
        numbers = [committed_calls() for _ in range(4)]
        fake = FakeExtractor(TransientError("overloaded"))

        result = handler.extract_calls(extractor=fake, only=numbers)

        assert (result["status"], result["postponed"]) == ("SUCCESS", 3)
        assert result["stopped"] == "3 calls in a row postponed, last: overloaded"
        assert len(fake.texts) == 3
        assert all(extractions(n) == [] for n in numbers)

    def test_misconfiguration_fails_the_run_without_raising(self, committed_calls) -> None:
        number = committed_calls()
        result = handler.extract_calls(extractor=FakeExtractor(ExtractorMisconfigured("403")), only=[number])
        assert result["status"] == "FAILED"
        assert extractions(number) == []

    def test_disabled_without_an_extractor(self, committed_calls, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(handler.settings, "extract_enabled", False)
        assert handler.extract_calls() == {"status": "SKIPPED", "reason": "disabled"}

    def test_closed_calls_are_not_read(self, committed_calls) -> None:
        number = committed_calls()
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE silver.call SET closes_at = now() - interval '1 day' WHERE call_number = :n"), {"n": number}
            )
        fake = FakeExtractor(SUCCESS)
        handler.extract_calls(extractor=fake, only=[number])
        assert fake.texts == []


# Below: one transaction rolled back after each test (the `conn` fixture), facts applied directly


@pytest.fixture
def offer(conn: Connection) -> Callable[..., str]:
    file_id = conn.execute(
        text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('t', 't', :p, '1') RETURNING id"),
        {"p": str(uuid.uuid4())},
    ).scalar_one()

    def _offer(description: str = "Opis", for_sme: bool | None = None, origin: str | None = None, **columns) -> str:
        number = f"xlsx:{uuid.uuid4()}"
        conn.execute(
            text(
                "INSERT INTO silver.call (call_number, source, url, canonical_url, title, description, for_sme, "
                "for_sme_origin, last_run_id, last_seen_at, _file_id, _row_hash) "
                "VALUES (:n, 'xlsx', :u, :u, 'Nabór', :d, :sme, :origin, 'r', now(), :f, 'h')"
            ),
            {"n": number, "u": f"https://example.test/{uuid.uuid4()}", "d": description, "sme": for_sme,
             "origin": origin, "f": file_id},
        )
        for column, value in columns.items():
            conn.execute(text(f"UPDATE silver.call SET {column} = :v WHERE call_number = :n"), {"v": value, "n": number})
        return number

    return _offer


def mart_offer(conn: Connection, number: str):
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
    return conn.execute(
        text("SELECT o.* FROM gold.mart_offer o JOIN silver.call c USING (offer_id) WHERE c.call_number = :n"),
        {"n": number},
    ).mappings().one()


def mart_criteria(conn: Connection, number: str, code: str) -> set[tuple]:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_criterion")
    rows = conn.execute(
        text(
            "SELECT m.value_text, m.strictness, m.confidence FROM gold.mart_criterion m "
            "JOIN silver.call c USING (offer_id) WHERE c.call_number = :n AND m.code = :code"
        ),
        {"n": number, "code": code},
    )
    return set(map(tuple, rows))


def apply(conn: Connection, number: str, **output) -> None:
    apply_facts(conn, number, facts_from(output))


class TestGold:
    def test_the_model_fills_a_size_nobody_states(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, sizes={"values": ["micro", "small"]})
        assert mart_criteria(conn, number, "SIZE") == {("micro", "soft", "llm"), ("small", "soft", "llm")}

    def test_a_column_beats_the_model(self, conn: Connection, offer) -> None:
        number = offer(for_sme=True, origin="column")
        apply(conn, number, sizes={"values": ["large"]})
        assert {row[2] for row in mart_criteria(conn, number, "SIZE")} == {"column"}

    def test_the_model_beats_a_regex(self, conn: Connection, offer) -> None:
        number = offer(for_sme=True, origin="heuristic")
        apply(conn, number, sizes={"values": ["micro"]})
        assert mart_criteria(conn, number, "SIZE") == {("micro", "soft", "llm")}

    def test_offer_gaps_are_filled_and_marked(self, conn: Connection, offer) -> None:
        number = offer()
        apply(
            conn,
            number,
            regions={"values": ["podlaskie"]},
            amount={"min": None, "max": 300000, "currency": "PLN"},
            support_form={"value": "loan"},
            groups={"values": ["startup", "research_body"]},
            pkd={"allowed": ["62.01.Z"], "excluded": []},
        )
        row = mart_offer(conn, number)
        assert (row["regions"], row["regions_confidence"]) == (["podlaskie"], "llm")
        assert (row["amount_min"], float(row["amount_max"]), row["currency"]) == (None, 300000.0, "PLN")
        assert row["support_form"] == "loan"
        # Only the kinds whose rule is soft: research_body could exclude the call
        assert "startup" in row["groups"] and "research_body" not in row["groups"]
        assert (row["pkd"], row["pkd_confidence"]) == (["62.01.Z"], "llm")
        assert row["ai_fields"] == {
            "regions": "llm", "amount": "llm", "support_form": "llm", "groups": "llm", "pkd": "llm"
        }

    def test_stated_offer_values_are_kept(self, conn: Connection, offer) -> None:
        number = offer(region="lubelskie", amount_max=50000, support_form="grant")
        apply(
            conn,
            number,
            regions={"values": ["podlaskie"]},
            amount={"min": 1, "max": 2, "currency": "EUR"},
            support_form={"value": "loan"},
        )
        row = mart_offer(conn, number)
        assert (row["regions"], row["regions_confidence"]) == (["lubelskie"], "rules")
        assert (float(row["amount_max"]), row["support_form"]) == (50000.0, "grant")
        assert row["ai_fields"] == {}

    def test_model_themes_replace_regex_themes_and_come_back_without_them(self, conn: Connection, offer) -> None:
        number = offer(description="Projekty eksportowe i targi zagraniczne")
        assert mart_offer(conn, number)["themes"] == ["EXPORT"]

        apply(conn, number, themes={"values": ["TRAINING"]})
        row = mart_offer(conn, number)
        assert (row["themes"], row["ai_fields"]) == (["TRAINING"], {"themes": "llm"})

        apply(conn, number)
        row = mart_offer(conn, number)
        assert (row["themes"], row["ai_fields"]) == (["EXPORT"], {})

    def test_guessed_profiles_and_pkd_reach_the_offer(self, conn: Connection, offer) -> None:
        number = offer()
        apply(
            conn,
            number,
            pkd_guess={"codes": ["03.12.Z", "03.22.Z"]},
            activity_profiles={"values": ["FISHING", "AQUACULTURE"]},
        )
        row = mart_offer(conn, number)
        assert (row["activity_profiles"], row["activity_confidence"]) == (["AQUACULTURE", "FISHING"], "inferred")
        assert (row["pkd"], row["pkd_confidence"]) == (["03.12.Z", "03.22.Z"], "inferred")
        assert row["ai_fields"] == {"pkd": "inferred", "activity_profiles": "inferred"}

    def test_a_stated_pkd_beats_a_guessed_one(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, pkd={"allowed": ["62.01.Z"], "excluded": []}, pkd_guess={"codes": ["63.11.Z"]})
        assert (mart_offer(conn, number)["pkd"], mart_offer(conn, number)["pkd_confidence"]) == (["62.01.Z"], "llm")

    def test_a_new_answer_replaces_the_guesses(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, pkd_guess={"codes": ["03.12.Z"]}, activity_profiles={"values": ["FISHING"]})
        apply(conn, number, activity_profiles={"values": ["TOURISM"]})
        row = mart_offer(conn, number)
        assert row["activity_profiles"] == ["TOURISM"]
        assert (row["pkd"], row["pkd_confidence"]) == ([], None)

    def test_budget_and_institution_fill_only_what_the_source_lacks(self, conn: Connection, offer) -> None:
        number = offer()
        apply(
            conn,
            number,
            budget={"amount": 350_000_000, "currency": "PLN"},
            institution={"name": "Narodowe Centrum Badań i Rozwoju"},
        )
        row = mart_offer(conn, number)
        assert (float(row["budget_pln"]), row["institution"]) == (350_000_000.0, "Narodowe Centrum Badań i Rozwoju")
        assert row["ai_fields"] == {"budget_pln": "llm", "institution": "llm"}

        stated = offer(budget_pln=1000, institution_name="PARP")
        apply(conn, stated, budget={"amount": 5, "currency": "PLN"}, institution={"name": "Inna"})
        row = mart_offer(conn, stated)
        assert (float(row["budget_pln"]), row["institution"]) == (1000.0, "PARP")
        assert row["ai_fields"] == {}

    def test_a_budget_in_another_currency_is_not_a_pln_budget(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, budget={"amount": 10_000_000, "currency": "EUR"})
        row = mart_offer(conn, number)
        assert (row["budget_pln"], row["ai_fields"]) == (None, {})

    def test_a_new_answer_without_details_clears_them(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, institution={"name": "NFOŚiGW"})
        apply(conn, number)
        assert mart_offer(conn, number)["institution"] is None
