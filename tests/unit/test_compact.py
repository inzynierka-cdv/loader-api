import pytest
from pydantic import ValidationError

from app.extraction.compact import FIELDS, Plan, passages, prepare, response_schema
from app.extraction.input import GAP, Document, build_text
from app.extraction.schema import CallExtraction

YEARS = "Wnioskodawca musi mieć co najmniej trzy zamknięte lata obrotowe."
OWN = "Minimalny wkład własny wynosi 15% kosztów kwalifikowalnych."
INTENSITY = "Maksymalny poziom dofinansowania projektu wynosi 70% wydatków kwalifikowalnych."


def source(body):
    return build_text("Nabór", [Document("regulation", "https://a.test/r.pdf", "R", body)], full=True)


def answer(**facts):
    return CallExtraction.model_validate({**dict.fromkeys(FIELDS), **facts})


def test_validated_rules_reduce_the_actual_response_schema():
    plan = prepare(source("\n".join([YEARS, OWN, INTENSITY])))
    assert set(plan.confirmed) == {"fiscal_years", "own_contribution", "aid_intensity"}
    assert plan.confirmed["fiscal_years"]["min_closed_years"] == 3
    assert plan.confirmed["own_contribution"]["document_url"] == "https://a.test/r.pdf"
    assert plan.confirmed["aid_intensity"]["max_percent"] == 70
    schema = response_schema(plan.requested)
    assert set(schema.model_fields) == set(FIELDS) - set(plan.confirmed)
    assert set(schema.model_json_schema()["required"]) == set(plan.requested)
    schema.model_validate(dict.fromkeys(plan.requested))
    with pytest.raises(ValidationError):
        schema.model_validate({})
    with pytest.raises(ValidationError):
        schema.model_validate(dict.fromkeys(FIELDS))
    kept, rejected = plan.resolve(answer())
    assert kept == plan.confirmed and rejected == []


@pytest.mark.parametrize("body", [
    YEARS + "\nNie dotyczy mikroprzedsiębiorstw.",
    YEARS + "\n" + YEARS.replace("trzy", "dwa"),
    "Nie wymaga się trzech zamkniętych lat obrotowych.",
    OWN.replace("15%", "115%"),
    INTENSITY.replace(".", ", z zastrzeżeniem pkt 5."),
])
def test_ambiguous_or_invalid_goes_to_the_model(body):
    plan = prepare(source(body))
    assert not plan.confirmed and plan.requested == FIELDS and body in plan.text


def test_partial_request_does_not_remove_the_confirmed_age():
    plan = prepare(source("Wnioskodawca musi prowadzić działalność gospodarczą od co najmniej 24 miesięcy."))
    assert "company_age" not in plan.requested
    age = plan.confirmed["company_age"]
    assert age["min_months"] == 24 and age["confidence"] == "document"
    kept, rejected = plan.resolve(answer(cost_types={"values": [], "evidence": "nieobecny cytat"}))
    assert kept == {"company_age": age} and rejected[0]["field"] == "cost_types"
    assert plan.cache_key != Plan(plan.text, plan.source_hash, {}).cache_key
    assert plan.cache_key != Plan(plan.text, "changed", plan.confirmed).cache_key


def test_changed_document_recomputes_facts_even_if_the_excerpt_is_identical():
    first = prepare(source(OWN))
    next_one = prepare(source(OWN.replace("15%", "12%")))
    assert first.text == next_one.text and first.cache_key != next_one.cache_key
    assert next_one.resolve(answer())[0]["own_contribution"]["min_percent"] == 12
    assert not prepare(source("Brak warunków.")).resolve(answer())[0]


def test_dense_document_preserves_an_exception_and_whole_blocks():
    body = "Wnioskodawca składa wniosek.\n" * 300 + YEARS + "\nNie dotyczy MŚP."
    selected = passages(body, 110, set(), set())
    assert YEARS + "\nNie dotyczy MŚP." in selected
    assert selected.startswith(GAP) and len(selected) <= 110


def test_duplicate_blocks_do_not_move_a_quote_to_another_document():
    body = "Wykluczone PKD 01.11.Z."
    original = build_text("Nabór", [Document(role, f"https://a.test/{role}", role, body)
                                     for role in ("regulation", "criteria")])
    plan = prepare(original)
    assert plan.text.count(body) == 1
    kept, _ = plan.resolve(answer(pkd={"allowed": [], "excluded": ["01.11.Z"], "evidence": body}))
    assert kept["pkd"]["document_url"] == "https://a.test/regulation"


def test_public_only_requires_an_explicit_closed_list_in_a_document():
    sentence = "Wnioskodawcami mogą być wyłącznie jednostki samorządu terytorialnego."
    assert prepare(source(sentence)).skip
    assert not prepare(sentence).skip
    for extra in ("Wsparcie trafia do firm.", "Operator udziela grantów.", "Partnerem może być MŚP.",
                  "Z wyjątkiem działania 2.", "Uprawnione są inne podmioty."):
        assert not prepare(source(sentence + "\n" + extra)).skip
