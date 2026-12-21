"""The deterministic half of the extraction: validation, mapping to facts, and how the client reads a response."""

from types import SimpleNamespace

import httpx2
import pytest
from google.auth import exceptions as auth_exceptions
from google.genai import errors, types

from app.config import settings
from app.extraction.client import ExtractorMisconfigured, GeminiExtractor, TransientError
from app.extraction.facts import Criterion, Tagged, facts_from
from app.extraction.schema import CallExtraction
from app.extraction.validate import normalize, pkd_code, validate

TEXT = """Tytuł: Ścieżka SMART – „Innowacje w MŚP”
Program: FENG.01.01
Dla kogo: mikro, małe i średnie przedsiębiorstwa
Opis: Dofinansowanie projektu wynosi od 1 mln zł do 20 mln zł. Poziom dofinansowania do 70% kosztów.
Wsparcie w formie dotacji. Wykluczone PKD 01.11.Z.
Wnioskodawca: organizacja rybacka prowadząca chów lub hodowlę ryb w wodach śródlądowych.
NARODOWE CENTRUM BADAŃ I ROZWOJU ogłasza nabór. Jaka jest pula środków na nabór wniosków? 350 mln PLN"""
FISHING_QUOTE = "organizacja rybacka prowadząca chów lub hodowlę ryb w wodach śródlądowych"


def extraction(**facts) -> CallExtraction:
    fields = {name: None for name in CallExtraction.model_fields}
    return CallExtraction.model_validate({**fields, **facts})


class TestValidate:
    def test_fact_with_a_quote_from_the_text_is_kept(self) -> None:
        kept, rejected = validate(
            extraction(sizes={"values": ["micro", "small", "medium", "small"], "evidence": "mikro, małe i średnie"}),
            TEXT,
        )
        assert kept == {
            "sizes": {
                "values": ["micro", "small", "medium"],
                "evidence": "mikro, małe i średnie",
                "confidence": "llm",
                "document_url": None,
            }
        }
        assert rejected == []

    def test_quote_is_compared_without_case_spacing_quotes_and_dashes(self) -> None:
        kept, _ = validate(
            extraction(themes={"values": ["R_AND_D"], "evidence": 'ścieżka  smart - "innowacje w mśp"'}), TEXT
        )
        assert "themes" in kept

    def test_invented_quote_is_rejected(self) -> None:
        kept, rejected = validate(
            extraction(regions={"values": ["mazowieckie"], "evidence": "tylko dla firm z Mazowsza"}), TEXT
        )
        assert kept == {}
        assert rejected == [
            {
                "field": "regions",
                "reason": "evidence_not_in_text",
                "fact": {"values": ["mazowieckie"], "evidence": "tylko dla firm z Mazowsza"},
            }
        ]

    @pytest.mark.parametrize(
        ("fact", "reason"),
        [
            ({"amount": {"min": 2e7, "max": 1e6, "currency": "PLN", "evidence": "od 1 mln zł do 20 mln zł"}}, "min_above_max"),
            ({"amount": {"min": None, "max": None, "currency": "PLN", "evidence": "od 1 mln zł"}}, "empty"),
            ({"aid_intensity": {"min_percent": None, "max_percent": 170, "evidence": "do 70% kosztów"}}, "out_of_range"),
            ({"sizes": {"values": [], "evidence": "mikro, małe"}}, "empty"),
            ({"pkd": {"allowed": [], "excluded": ["rolnictwo"], "evidence": "Wykluczone PKD"}}, "pkd_invalid"),
            ({"support_form": {"value": "grant", "evidence": ""}}, "evidence_missing"),
            ({"pkd_guess": {"codes": ["rybactwo"], "evidence": FISHING_QUOTE}}, "pkd_invalid"),
            ({"pkd_guess": {"codes": [], "evidence": FISHING_QUOTE}}, "empty"),
            ({"activity_profiles": {"values": [], "evidence": FISHING_QUOTE}}, "empty"),
        ],
    )
    def test_values_that_make_no_sense_are_rejected(self, fact: dict, reason: str) -> None:
        kept, rejected = validate(extraction(**fact), TEXT)
        assert kept == {}
        assert [r["reason"] for r in rejected] == [reason]

    def test_pkd_codes_get_one_shape(self) -> None:
        kept, _ = validate(
            extraction(pkd={"allowed": [], "excluded": ["0111Z", "01.11.Z"], "evidence": "Wykluczone PKD 01.11.Z"}),
            TEXT,
        )
        assert kept["pkd"]["excluded"] == ["01.11.Z"]

    def test_a_guess_is_kept_when_its_quote_is_in_the_text(self) -> None:
        kept, rejected = validate(
            extraction(
                pkd_guess={"codes": ["0312Z", "03.12.Z", "03.22.Z"], "evidence": FISHING_QUOTE},
                activity_profiles={"values": ["FISHING", "AQUACULTURE", "FISHING"], "evidence": FISHING_QUOTE},
            ),
            TEXT,
        )
        assert rejected == []
        assert kept["pkd_guess"]["codes"] == ["03.12.Z", "03.22.Z"]
        assert kept["activity_profiles"]["values"] == ["FISHING", "AQUACULTURE"]

    def test_a_guess_without_a_quote_is_rejected(self) -> None:
        kept, rejected = validate(
            extraction(activity_profiles={"values": ["IT"], "evidence": "firmy informatyczne"}), TEXT
        )
        assert kept == {}
        assert [r["reason"] for r in rejected] == ["evidence_not_in_text"]

    def test_an_unknown_profile_does_not_pass_the_schema(self) -> None:
        with pytest.raises(ValueError):
            extraction(activity_profiles={"values": ["SPACE_MINING"], "evidence": FISHING_QUOTE})


@pytest.mark.parametrize(
    ("raw", "code"),
    [("62.01.Z", "62.01.Z"), ("6201Z", "62.01.Z"), ("62.01", "62.01"), ("62", "62"), ("62.1", "62.1"), ("IT", None)],
)
def test_pkd_code(raw: str, code: str | None) -> None:
    assert pkd_code(raw) == code


def test_normalize() -> None:
    assert normalize("  Ala\n ma „KOTA” – i psa ") == 'ala ma "kota" - i psa'


class TestDetails:
    def test_budget_and_institution_from_the_text_are_kept(self) -> None:
        kept, rejected = validate(
            extraction(
                budget={"amount": 350_000_000, "currency": "PLN", "evidence": "350 mln PLN"},
                institution={"name": " Narodowe  Centrum Badań i Rozwoju", "evidence": "CENTRUM BADAŃ I ROZWOJU ogłasza"},
            ),
            TEXT,
        )
        assert rejected == []
        assert kept["budget"]["amount"] == 350_000_000
        assert kept["institution"]["name"] == "Narodowe Centrum Badań i Rozwoju"

    def test_an_institution_named_differently_than_in_the_text_is_rejected(self) -> None:
        # An expanded or invented name would replace the source's own, so it must be the text's
        _, rejected = validate(
            extraction(institution={"name": "NCBR", "evidence": "CENTRUM BADAŃ I ROZWOJU ogłasza"}), TEXT
        )
        assert [r["reason"] for r in rejected] == ["name_not_in_text"]

    def test_a_zero_budget_is_rejected(self) -> None:
        _, rejected = validate(extraction(budget={"amount": 0, "currency": "PLN", "evidence": "350 mln PLN"}), TEXT)
        assert [r["reason"] for r in rejected] == ["out_of_range"]

    def test_details_become_facts(self) -> None:
        facts = facts_from(
            {"budget": {"amount": 3.5e8, "currency": "PLN"}, "institution": {"name": "Narodowe Centrum Badań i Rozwoju"}}
        )
        assert (facts.budget, facts.institution) == ((3.5e8, "PLN", "llm"), ("Narodowe Centrum Badań i Rozwoju", "llm"))
        assert facts.criteria == []


class TestFacts:
    def test_every_fact_becomes_a_soft_criterion(self) -> None:
        facts = facts_from(
            {
                "sizes": {"values": ["micro", "small"]},
                "groups": {"values": ["consortium"]},
                "regions": {"values": ["country"]},
                "amount": {"min": 1e6, "max": 2e7, "currency": "PLN"},
                "aid_intensity": {"min_percent": None, "max_percent": 70},
                "support_form": {"value": "grant"},
                "themes": {"values": ["R_AND_D"]},
                "pkd": {"allowed": ["62.01.Z"], "excluded": ["01.11.Z"]},
            }
        )
        assert facts.criteria == [
            Criterion("SIZE", "in", "micro"),
            Criterion("SIZE", "in", "small"),
            Criterion("GROUP", "in", "consortium"),
            Criterion("REGION", "in", "country"),
            Criterion("AMOUNT", "between", "PLN", 1e6, 2e7),
            Criterion("AID_INTENSITY", "lte", None, 70),
            Criterion("OWN_CONTRIBUTION", "gte", value_num=30),
            Criterion("SUPPORT_FORM", "eq", "grant"),
        ]
        assert facts.themes == [Tagged("R_AND_D")]
        assert facts.pkd == [("62.01.Z", "allowed", "llm"), ("01.11.Z", "excluded", "llm")]
        assert {c.strictness for c in facts.criteria} == {"soft"}

    def test_guesses_are_inferred_facts(self) -> None:
        facts = facts_from(
            {
                "pkd_guess": {"codes": ["03.12.Z"]},
                "activity_profiles": {"values": ["FISHING", "AQUACULTURE"]},
            }
        )
        assert facts.pkd == [("03.12.Z", "allowed", "inferred")]
        assert facts.activities == ["FISHING", "AQUACULTURE"]
        assert facts.criteria == []

    def test_stated_own_contribution_wins_over_the_derived_one(self) -> None:
        facts = facts_from(
            {"aid_intensity": {"min_percent": 50, "max_percent": 70}, "own_contribution": {"min_percent": 40}}
        )
        assert facts.criteria == [
            Criterion("AID_INTENSITY", "between", None, 50, 70),
            Criterion("OWN_CONTRIBUTION", "gte", value_num=40),
        ]

    def test_nothing_stated_gives_no_facts(self) -> None:
        facts = facts_from({})
        assert (facts.criteria, facts.themes, facts.pkd, facts.activities) == ([], [], [], [])


class FakeModels:
    def __init__(self, outcome) -> None:
        self.outcome = outcome
        self.kwargs: dict = {}

    def generate_content(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def client(outcome) -> SimpleNamespace:
    return SimpleNamespace(models=FakeModels(outcome))


USAGE = types.GenerateContentResponseUsageMetadata(
    prompt_token_count=900, candidates_token_count=100, thoughts_token_count=20
)


def response(
    parsed: CallExtraction | None = None,
    text: str | None = None,
    finish: types.FinishReason = types.FinishReason.STOP,
) -> types.GenerateContentResponse:
    """What the SDK returns: it fills `parsed` itself when the JSON matches the schema."""
    body = text if text is not None else (parsed.model_dump_json() if parsed else "{}")
    candidate = types.Candidate(
        content=types.Content(role="model", parts=[types.Part(text=body)]), finish_reason=finish
    )
    return types.GenerateContentResponse(candidates=[candidate], usage_metadata=USAGE, parsed=parsed)


def api_error(code: int, status: str) -> errors.APIError:
    body = {"error": {"code": code, "message": "nope", "status": status}}
    return (errors.ServerError if code >= 500 else errors.ClientError)(code, body)


class TestGeminiExtractor:
    def test_success_carries_the_parsed_output_and_tokens_with_thinking(self) -> None:
        parsed = extraction()
        fake = client(response(parsed))
        result = GeminiExtractor(fake, "gemini-x", "low").extract("tekst")

        assert (result.status, result.extraction, result.input_tokens, result.output_tokens) == (
            "SUCCESS", parsed, 900, 120,
        )
        kwargs = fake.models.kwargs
        assert kwargs["model"] == "gemini-x"
        assert "tekst" in kwargs["contents"]
        config = kwargs["config"]
        assert config.response_schema is CallExtraction
        assert config.response_mime_type == "application/json"
        assert config.thinking_config.thinking_level == types.ThinkingLevel.LOW
        assert "Wyciągasz fakty" in config.system_instruction

    def test_partial_schema_validates_before_missing_fields_are_filled(self):
        fake = client(response(text='{"cost_types": null}'))
        result = GeminiExtractor(fake, "m").extract("tekst", requested=("cost_types",))
        assert result.status == "SUCCESS" and result.extraction == extraction()
        assert list(fake.models.kwargs["config"].response_schema.model_fields) == ["cost_types"]
        for malformed in ('{}', '{"cost_types": null, "company_age": null}'):
            fake = client(response(text=malformed))
            assert GeminiExtractor(fake, "m").extract("tekst", requested=("cost_types",)).status == "FAILED"

    def test_without_a_thinking_level_no_thinking_setting_is_sent(self) -> None:
        fake = client(response(extraction()))
        GeminiExtractor(fake, "m").extract("t")
        assert fake.models.kwargs["config"].thinking_config is None

    def test_valid_json_the_sdk_did_not_parse_is_still_read(self) -> None:
        result = GeminiExtractor(client(response(text=extraction().model_dump_json())), "m").extract("t")
        assert (result.status, result.extraction) == ("SUCCESS", extraction())

    def test_output_that_does_not_match_the_schema_fails(self) -> None:
        result = GeminiExtractor(client(response(text='{"sizes": 1}')), "m").extract("t")
        assert result.status == "FAILED"
        assert result.error.startswith("invalid_output")
        assert (result.input_tokens, result.output_tokens) == (900, 120)

    @pytest.mark.parametrize("finish", [types.FinishReason.MAX_TOKENS, types.FinishReason.SAFETY])
    def test_an_unfinished_answer_fails(self, finish: types.FinishReason) -> None:
        result = GeminiExtractor(client(response(extraction(), finish=finish)), "m").extract("t")
        assert (result.status, result.error) == ("FAILED", f"finish_reason: {finish.name}")

    def test_a_blocked_prompt_fails(self) -> None:
        blocked = types.GenerateContentResponse(
            candidates=[],
            prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason=types.BlockedReason.SAFETY),
            usage_metadata=USAGE,
        )
        result = GeminiExtractor(client(blocked), "m").extract("t")
        assert (result.status, result.error) == ("FAILED", "blocked: SAFETY")

    @pytest.mark.parametrize(
        ("error", "raised"),
        [
            # A request the API refuses is not this call's answer: a bad setting would fail every call
            (api_error(400, "INVALID_ARGUMENT"), TransientError),
            (api_error(429, "RESOURCE_EXHAUSTED"), TransientError),
            (api_error(503, "UNAVAILABLE"), TransientError),
            (httpx2.ConnectError("down"), TransientError),
            (api_error(401, "UNAUTHENTICATED"), ExtractorMisconfigured),
            (api_error(403, "PERMISSION_DENIED"), ExtractorMisconfigured),
            (api_error(404, "NOT_FOUND"), ExtractorMisconfigured),
            (auth_exceptions.RefreshError("expired"), ExtractorMisconfigured),
        ],
    )
    def test_errors_that_are_not_about_this_call_are_raised(self, error: Exception, raised: type[Exception]) -> None:
        with pytest.raises(raised):
            GeminiExtractor(client(error), "m").extract("t")

    def test_a_missing_credentials_file_is_a_misconfiguration(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "vertex_credentials_file", "/nonexistent/adc.json")
        with pytest.raises(ExtractorMisconfigured):
            GeminiExtractor.from_settings()
