"""Section selection and advisory-only evidence, without paid model requests."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from conftest import fixture_bytes
from google.genai import types
from pydantic import ValidationError

from app.core.parsers import parse_records
from app.core.registry import CONTRACTS
from app.extraction import chapters, compact
from app.extraction.client import GeminiExtractor
from app.extraction.facts import facts_from
from app.extraction.input import Document, ExtractionInput, build_text
from app.handlers import extract_calls as handler

OWN = "Minimalny wkład własny wynosi 15%."
URL = "https://example.test/a.pdf"


def source(body, *criteria):
    documents = [Document("regulation", URL, "Regulamin", body)]
    documents.extend(Document("criteria", f"{URL}/{i}", "Kryteria", text) for i, text in enumerate(criteria))
    return build_text("Nabór", documents, full=True)


def answer(**kwargs):
    return chapters.Answer.model_validate({**dict.fromkeys(compact.FIELDS), "uncertain_fields": [], **kwargs})


def test_heading_changes_the_scope_without_a_colon():
    body = f"Rozdział I. Warunki dla dużych przedsiębiorstw\n§ 1\n{OWN}\nRozdział II. Kontakt\nEmail biura"
    plan = chapters.prepare(source(body))
    assert "Warunki dla dużych przedsiębiorstw\n§ 1\n" + OWN in plan.text
    assert "Email biura" not in plan.text and plan.requested == compact.FIELDS
    assert not plan.confirmed and plan.version != compact.VERSION
    kept, rejected = plan.resolve(answer(own_contribution={"min_percent": 15, "evidence": OWN}))
    fact = kept["own_contribution"]
    assert not rejected and fact["section"].startswith("Rozdział I.") and fact["paragraph"] == "§ 1"
    assert fact["document_url"] == URL and fact["section_line"] == 1 and fact["review_required"]
    assert facts_from(kept).criteria[0].strictness == "soft"


def test_references_follow_transitive_edges_and_cycles_but_not_unrelated_sections():
    body = ("§ 1 Zasady\nPatrz § 3 ust. 2.\n§ 2 Kontakt\nDane redakcji\n"
            "§ 3 Korespondencja\nPatrz § 4.\n§ 4 Tryb odwoławczy\nZgodnie z § 1.")
    plan = chapters.prepare(source(body))
    assert [s.selected for s in plan.sections] == [True, False, True, True]
    assert "Patrz § 4." in plan.text and "Zgodnie z § 1." in plan.text and "Dane redakcji" not in plan.text
    changed = chapters.prepare(source(body.replace("Dane redakcji", "Dane wydawcy")))
    assert plan.text == changed.text and plan.cache_key != changed.cache_key


def test_chapter_reference_and_exception_inside_procedural_section():
    body = ("Rozdział I. Warunki\nPatrz rozdział III.\nRozdział II. Kontakt\nDane biura\n"
            "Rozdział III. Korespondencja\nTreść listu\nRozdział IV. Tryb odwoławczy\nNie dotyczy mikrofirm.")
    plan = chapters.prepare(source(body))
    assert [s.selected for s in plan.sections] == [True, False, True, True]


@pytest.mark.parametrize("body", [
    "Nieznana struktura\n" + "Treść " * 4000 + OWN,
    "§ 1 Zasady\nPatrz § 9.\n§ 2 Kontakt\nDane biura",
    "§ 1 Zasady\nPatrz § 2–3.\n§ 2 Kontakt\nX\n§ 3 Kontakt\nY",
    "§ 1 Zasady\nPatrz § 2.\n§ 2 Kontakt\nX\n§ 2 Kontakt\nY",
])
def test_unresolved_structure_keeps_everything(body):
    plan = chapters.prepare(source(body))
    assert all(s.selected and s.text in plan.text for s in plan.sections)
    assert not plan.skip


def test_no_rule_or_skip_can_replace_reading_the_documents():
    plan = chapters.prepare(source("Wnioskodawcami mogą być wyłącznie gminy.", OWN))
    assert not plan.skip and plan.requested == compact.FIELDS
    assert OWN in plan.text


def test_uncertainty_is_recorded_and_cannot_reappear_through_complement():
    body = OWN + "\nDla pozostałych firm wkład wynosi 30%.\nDofinansowanie do 80%."
    plan = chapters.prepare(source(body))
    kept, rejected = plan.resolve(answer(
        uncertain_fields=["own_contribution"],
        own_contribution={"min_percent": 15, "evidence": OWN},
        aid_intensity={"min_percent": None, "max_percent": 80, "evidence": "Dofinansowanie do 80%."},
    ))
    assert rejected[0]["reason"] == "uncertain_context"
    assert [c.code for c in facts_from(kept).criteria] == ["AID_INTENSITY"]
    with pytest.raises(ValidationError):
        answer(uncertain_fields=["not_a_field"])


def test_quote_must_be_unique_and_cannot_reference_an_inserted_marker():
    for body, quote in [(source(OWN, OWN), OWN), (source(OWN), "[Sekcja od wiersza 1]")]:
        kept, rejected = chapters.prepare(body).resolve(answer(
            own_contribution={"min_percent": 15, "evidence": quote},
        ))
        assert not kept and rejected


def test_real_pdf_preserves_the_allocation_and_the_component_amounts():
    [row] = parse_records(CONTRACTS["call_document"], fixture_bytes("documents/regulamin.pdf"))
    body = source(row["text"])
    plan = chapters.prepare(body)
    section, = [s for s in plan.sections if s.heading.startswith("8. Kwota")]
    assert section.selected and section.text in plan.text
    assert "15 000 000,00 zł" in section.text and "833 333,33 zł" in section.text
    assert "15 000 000,00 zł" not in compact.prepare(body).text
    assert "wyłącznie publiczna uczelnia" in plan.text
    assert any(not s.selected for s in plan.sections)


def test_real_docx_keeps_definitions_and_paragraph_numbers():
    [row] = parse_records(CONTRACTS["call_document"], fixture_bytes("documents/regulamin.docx"))
    plan = chapters.prepare(source(row["text"]))
    assert "Beneficjent |" in plan.text
    assert any(s.heading == "§ 2 Przedmiot postępowania" and s.selected for s in plan.sections)


def test_handler_selects_full_sources_and_client_uses_chapter_schema(monkeypatch):
    body = source("§ 1 Warunki\n" + OWN)
    monkeypatch.setattr(handler.settings, "extract_chapters", True)
    monkeypatch.setattr(handler.settings, "extract_compact", True)
    load = Mock(return_value=[ExtractionInput("n", body, "hash")])
    monkeypatch.setattr(handler, "load_inputs", load)
    db = Mock()
    db.execute.return_value = []
    [row] = handler.pending(db, "test-model", 1)
    load.assert_called_once_with(db, None, full=True)
    assert row.version == chapters.VERSION and isinstance(row.plan, chapters.Plan)
    api = Mock()
    api.models.generate_content.return_value = SimpleNamespace(
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)], usage_metadata=None,
        parsed=None, text=answer(uncertain_fields=["own_contribution"]).model_dump_json(),
    )
    result = GeminiExtractor(api, "test-model").extract(row.input_text, chapters=True)
    assert result.extraction.uncertain_fields == ["own_contribution"]
    config = api.models.generate_content.call_args.kwargs["config"]
    assert config.response_schema is chapters.Answer and "uncertain_fields" in config.system_instruction
    assert row.plan.resolve(result.extraction)[1][0]["reason"] == "uncertain_context"
