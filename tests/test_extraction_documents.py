"""Extraction v6 against the database (migration 021): the regulamin in the model's input, facts quoted from it in
silver and gold, and how they rank against what sources state. One transaction per test, rolled back."""

from sqlalchemy import Connection, text

from app.api.offers import get_offer
from app.extraction.facts import apply_facts, facts_from
from app.extraction.input import load_inputs, segments
from tests.test_call_documents import PDF, land_document, own_documents, page_url
from tests.test_call_pages import add_call, land_page
from tests.test_extract_calls import mart_criteria, mart_offer, offer  # noqa: F401  (offer is a fixture)

REGULATION = "https://example.test/regulamin.pdf"


def document(**fact) -> dict:
    return {**fact, "confidence": "document", "evidence": "Wnioskodawcą może być wyłącznie JST", "document_url": REGULATION}


def apply(conn: Connection, number: str, **output) -> None:
    apply_facts(conn, number, facts_from(output))


def criteria_rows(conn: Connection, number: str, code: str) -> list:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_criterion")
    return conn.execute(
        text(
            "SELECT m.* FROM gold.mart_criterion m JOIN silver.call c USING (offer_id) "
            "WHERE c.call_number = :n AND m.code = :code ORDER BY m.value_text"
        ),
        {"n": number, "code": code},
    ).mappings().all()


class TestInput:
    def test_the_model_reads_the_regulamin_of_the_calls_page(self, conn: Connection) -> None:
        url = page_url()
        number = add_call(conn, url)
        land_page(conn, url, own_documents())
        regulamin = conn.execute(
            text("SELECT doc_url FROM silver.v_page_document_choice WHERE url = :u AND role = 'regulation'"), {"u": url}
        ).scalar_one()
        [before] = load_inputs(conn, [number])
        land_document(conn, regulamin, PDF)

        [after] = load_inputs(conn, [number])

        assert after.text_hash != before.text_hash
        parts = segments(after.input_text)
        assert [(p.kind, p.url) for p in parts] == [("call", None), ("regulation", regulamin)]
        assert parts[1].text.lstrip().startswith("[s. 1]")

    def test_a_call_without_documents_reads_as_before(self, conn: Connection) -> None:
        number = add_call(conn, page_url())
        [model_input] = load_inputs(conn, [number])
        base = conn.execute(
            text("SELECT input_text, text_hash FROM silver.v_extraction_input WHERE call_number = :n"), {"n": number}
        ).one()
        assert (model_input.input_text, model_input.text_hash) == tuple(base)


class TestGold:
    def test_a_fact_from_the_regulamin_is_hard_and_says_where_it_is(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, sizes=document(values=["micro", "small"]))
        rows = criteria_rows(conn, number, "SIZE")
        assert [(r["value_text"], r["strictness"], r["confidence"]) for r in rows] == [
            ("micro", "hard", "document"), ("small", "hard", "document")
        ]
        assert {(r["evidence"], r["document_url"]) for r in rows} == {
            ("Wnioskodawcą może być wyłącznie JST", REGULATION)
        }

    def test_the_regulamin_beats_the_page(self, conn: Connection, offer) -> None:
        number = offer()
        apply(
            conn,
            number,
            regions={"values": ["podlaskie"], "confidence": "llm", "evidence": "x"},
            amount={"min": None, "max": 300_000, "currency": "PLN", "confidence": "document", "evidence": "y",
                    "document_url": REGULATION},
        )
        row = mart_offer(conn, number)
        assert row["ai_fields"] == {"regions": "llm", "amount": "document"}
        assert (row["regions_confidence"], float(row["amount_max"])) == ("llm", 300_000.0)

    def test_a_sources_column_beats_the_regulamin_and_the_clash_is_shown(self, conn: Connection, offer) -> None:
        number = offer(for_sme=True, origin="column")
        apply(conn, number, sizes=document(values=["large"]))
        assert {row[2] for row in mart_criteria(conn, number, "SIZE")} == {"column"}
        clash = conn.execute(
            text("SELECT stated, from_document, document_url FROM ops.v_fact_conflicts WHERE document_call = :n"),
            {"n": number},
        ).one()
        assert clash == (["in medium", "in micro", "in small"], ["in large"], REGULATION)

    def test_a_new_listing_row_keeps_the_regulamin_facts(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, sizes=document(values=["micro"]))
        conn.execute(text("UPDATE silver.call SET description = 'Nowy opis' WHERE call_number = :n"), {"n": number})
        assert ("micro", "hard", "document") in mart_criteria(conn, number, "SIZE")

    def test_a_regulamin_for_local_authorities_only_excludes_companies(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, beneficiaries=document(values=["local_authority", "ngo"], open_to_any_entity=False))
        assert mart_criteria(conn, number, "SIZE") == {("no", "hard", "document")}
        row = mart_offer(conn, number)
        assert (row["beneficiaries"], row["beneficiaries_confidence"]) == (["local_authority", "ngo"], "document")
        assert row["ai_fields"] == {"beneficiaries": "document"}
        [size] = criteria_rows(conn, number, "SIZE")
        assert (size["evidence"], size["document_url"]) == ("Wnioskodawcą może być wyłącznie JST", REGULATION)

    def test_the_same_list_off_the_page_only_warns(self, conn: Connection, offer) -> None:
        number = offer()
        apply(
            conn,
            number,
            beneficiaries={"values": ["local_authority"], "open_to_any_entity": False, "confidence": "llm", "evidence": "x"},
        )
        assert mart_criteria(conn, number, "SIZE") == {("no", "soft", "llm")}

    def test_companies_of_the_regulamin_keep_its_sizes(self, conn: Connection, offer) -> None:
        number = offer()
        apply(
            conn,
            number,
            beneficiaries=document(values=["enterprise"], open_to_any_entity=False),
            sizes=document(values=["micro", "small", "medium"]),
        )
        assert mart_criteria(conn, number, "SIZE") == {
            ("micro", "hard", "document"), ("small", "hard", "document"), ("medium", "hard", "document")
        }

    def test_new_fields_reach_the_offer_and_the_api(self, conn: Connection, offer) -> None:
        number = offer()
        apply(
            conn,
            number,
            cost_types=document(values=["EQUIPMENT", "SOFTWARE"]),
            areas={"areas": [{"name": "powiat bieszczadzki", "kind": "county"}], "confidence": "llm", "evidence": "x"},
            project_value=document(min_eligible_cost=500_000, max_eligible_cost=None, currency="PLN"),
        )
        row = mart_offer(conn, number)
        assert (row["cost_types"], row["cost_types_confidence"]) == (["EQUIPMENT", "SOFTWARE"], "document")
        # units (TERYT) depend on the register being loaded: tests/test_reference_data.py checks them
        assert [(a["name"], a["kind"]) for a in row["areas"]] == [("powiat bieszczadzki", "county")]
        assert row["areas_confidence"] == "llm"
        assert row["ai_fields"] == {"cost_types": "document", "areas": "llm"}

        conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_criterion")
        api = get_offer(conn, str(row["offer_id"]), ["PROJECT_VALUE"])
        assert api.cost_types == ["EQUIPMENT", "SOFTWARE"]
        assert [(a.name, a.kind) for a in api.areas] == [("powiat bieszczadzki", "county")]
        [value] = api.criteria
        assert (value.operator, value.value_num, value.confidence, value.document_url) == (
            "gte", 500_000, "document", REGULATION
        )

    def test_a_new_answer_replaces_the_model_tables(self, conn: Connection, offer) -> None:
        number = offer()
        apply(conn, number, cost_types=document(values=["EQUIPMENT"]),
              beneficiaries=document(values=["ngo"], open_to_any_entity=False))
        apply(conn, number)
        row = mart_offer(conn, number)
        assert (row["cost_types"], row["beneficiaries"], row["ai_fields"]) == ([], [], {})

    def test_the_offer_lists_the_documents_the_model_read(self, conn: Connection) -> None:
        url = page_url()
        number = add_call(conn, url)
        land_page(conn, url, own_documents())
        regulamin = conn.execute(
            text("SELECT doc_url FROM silver.v_page_document_choice WHERE url = :u AND role = 'regulation'"), {"u": url}
        ).scalar_one()
        land_document(conn, regulamin, PDF)
        documents = mart_offer(conn, number)["documents"]
        assert [(d["role"], d["url"]) for d in documents] == [("regulation", regulamin)]
