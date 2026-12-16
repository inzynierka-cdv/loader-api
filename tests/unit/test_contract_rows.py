from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from conftest import file_meta, fixture_bytes

from app.core.contracts import TableSpec, _check_spec, load_contracts
from app.core.parsers import parse_records
from app.core.processing import RejectedFile, build_table
from app.core.registry import CONTRACTS
from scripts.migrate import MARTS_DIR


def build(source: str, fixture: str, table: int = 0):
    contract = CONTRACTS[source]
    records = parse_records(contract, fixture_bytes(fixture))
    return build_table(contract.core[table], {"file": file_meta(), "records": records}, file_id=1)


def spec(**overrides: Any) -> TableSpec:
    base = {
        "table": "silver.demo",
        "from": "$.records[*]",
        "map": {"name": "@.name", "amount": "@.amount"},
        "key": ["name"],
    }
    return TableSpec.model_validate(base | overrides)


def run(table_spec: TableSpec, *records: dict[str, Any]):
    return build_table(table_spec, {"file": file_meta(), "records": list(records)}, file_id=7)


class TestEveryContract:
    def test_all_contracts_load(self) -> None:
        assert sorted(load_contracts()) == [
            "bzp", "call_document", "call_page", "corrections", "feng", "govpl", "parp_calls", "portal", "sedia",
            "ted", "teryt", "xlsx",
        ]

    @pytest.mark.parametrize("source", sorted(CONTRACTS))
    def test_marts_exist_as_sql_files(self, source: str) -> None:
        known = {path.stem for path in MARTS_DIR.glob("*.sql")}
        assert set(CONTRACTS[source].marts) <= known


class TestFixtures:
    @pytest.mark.parametrize(
        ("source", "fixture", "rows", "rejected", "duplicates"),
        [
            ("sedia", "sedia_search.json", 11, 0, 1),
            ("bzp", "bzp_notices.json", 6, 0, 0),
            ("ted", "ted_notices.json", 12, 0, 0),
            ("xlsx", "xlsx_krajowe.xlsx", 52, 0, 19),
            ("xlsx", "xlsx_regionalne.xlsx", 124, 5, 6),
            ("feng", "feng_harmonogram.xlsx", 26, 0, 0),
            ("feng", "feng_paih.xlsx", 12, 0, 1),
            ("portal", "portal_calls.html", 10, 0, 0),
            ("govpl", "govpl_nfosigw.html", 38, 0, 0),
            ("govpl", "govpl_mrirw.html", 24, 0, 0),
        ],
    )
    def test_counts(self, source: str, fixture: str, rows: int, rejected: int, duplicates: int) -> None:
        built = build(source, fixture)
        assert (len(built.rows), len(built.rejected), built.duplicates) == (rows, rejected, duplicates)

    @pytest.mark.parametrize(
        ("source", "fixture"),
        [
            ("sedia", "sedia_search.json"),
            ("xlsx", "xlsx_krajowe.xlsx"),
            ("xlsx", "xlsx_regionalne.xlsx"),
            ("feng", "feng_harmonogram.xlsx"),
            ("portal", "portal_calls.html"),
            ("govpl", "govpl_nfosigw.html"),
            ("govpl", "govpl_mrirw.html"),
        ],
    )
    def test_offers_have_what_the_table_requires(self, source: str, fixture: str) -> None:
        for row in build(source, fixture).rows:
            assert row["call_number"].startswith(f"{source}:")
            assert row["source"] == source
            assert row["title"]
            assert row["last_run_id"] == "run-1"
            assert row["last_seen_at"].isoformat() == "2026-11-22T12:00:00+00:00"
            assert row["_file_id"] == 1
            assert len(row["_row_hash"]) == 64
            if row["opens_at"] and row["closes_at"]:
                assert row["opens_at"] <= row["closes_at"]

    def test_row_hash_does_not_change_with_the_run(self) -> None:
        contract = CONTRACTS["portal"]
        records = parse_records(contract, fixture_bytes("portal_calls.html"))
        hashes = []
        for run_id, landed in (("run-1", "2026-11-22T12:00:00+00:00"), ("run-2", "2026-11-23T12:00:00+00:00")):
            document = {"file": file_meta(run_id=run_id, landed_at=landed), "records": records}
            hashes.append([row["_row_hash"] for row in build_table(contract.core[0], document, 1).rows])
        assert hashes[0] == hashes[1]

    def test_bzp_notice(self) -> None:
        row = build("bzp", "bzp_notices.json").rows[0]
        assert row["buyer_nip"] == "6761067788"
        assert row["buyer_voivodeship"] == "małopolskie"
        assert row["buyer_country"] == "PL"
        assert row["order_kind"] == "supplies"
        assert row["main_cpv"] == row["cpv_codes"][0]
        assert row["url"].startswith("https://ezamowienia.gov.pl/")
        # `object_id` only feeds the URL
        assert "object_id" not in row

    def test_ted_notice_lists_countries(self) -> None:
        row = build("ted", "ted_notices.json").rows[0]
        assert row["buyer_country"] == "DNK"
        assert isinstance(row["performance_places"], list)
        assert row["published_at"].isoformat() == "2019-03-08T00:00:00+01:00"

    def test_sedia_offers_are_in_euro_and_keep_the_source_status(self) -> None:
        rows = build("sedia", "sedia_search.json").rows
        assert {row["currency"] for row in rows} == {"EUR"}
        assert {row["source_status"] for row in rows} <= {"announced", "open", "closed", "unknown"}

    def test_sedia_cascade_call_gets_its_own_name_and_page(self) -> None:
        contract = CONTRACTS["sedia"]
        records = parse_records(contract, fixture_bytes("sedia_search.json"))
        built = build_table(contract.core[0], {"file": file_meta(), "records": records}, 1)
        by_id = {}
        for record in records:  # the last record of an identifier wins, as in the table
            by_id[record["metadata"]["identifier"][0]] = record
        for row in built.rows:
            meta = by_id[row["external_id"]]["metadata"]
            portal = by_id[row["external_id"]]["url"]
            assert row["support_form"] == "cascade_grant"
            assert row["canonical_url"] == portal  # the offer's identity does not move
            assert row["title"] == " ".join(meta["callTitle"][0].split())
            assert row["program"] == meta.get("projectAcronym", [None])[0]
            further = (meta.get("furtherInformation") or [""])[0]
            assert row["url"] == portal if 'href="http' not in further else row["url"] != portal
        assert any(row["url"] != row["canonical_url"] for row in built.rows)

    def test_sedia_cascade_call_reads_its_text_from_description_or_eligibility(self) -> None:
        rows = build("sedia", "sedia_search.json").rows
        assert all(row["description"] or row["eligibility_text"] for row in rows)
        # An empty description: the whole text of the call is in its eligibility field
        assert any(row["description"] is None and row["eligibility_text"] for row in rows)
        assert not any("<p" in (row["eligibility_text"] or "") for row in rows)

    def test_sedia_topic_reads_conditions_keywords_and_consortium(self) -> None:
        def topic(identifier: str, action: str) -> dict[str, Any]:
            return {
                "url": f"https://ec.europa.eu/info/funding-tenders/opportunities/portal/topic-details/{identifier}",
                "metadata": {
                    "identifier": [identifier],
                    "title": ["Advanced materials for batteries"],
                    "type": ["1"],
                    "descriptionByte": ["<p>Expected outcome: better batteries.</p>"],
                    "topicConditions": ["<h4>Eligible countries</h4><p>Described in Annex B.</p>"],
                    "keywords": ["Advanced materials", "digital skills"],
                    "typesOfAction": [action],
                },
            }

        built = run(
            CONTRACTS["sedia"].core[0],
            topic("HORIZON-CL4-2027-01", "HORIZON  Research and Innovation Actions"),
            topic("HORIZON-CL4-2027-02", "HORIZON Coordination and Support Actions"),
        )
        research, support = built.rows
        assert research["description"] == "Expected outcome: better batteries."
        assert research["eligibility_text"] == "Eligible countries Described in Annex B."
        assert research["area"] == "Advanced materials; digital skills"
        assert research["audience"] == ["konsorcjum"]
        # A coordination action may have one applicant: it says nothing about consortia
        assert support["audience"] is None
        assert "action_type_tmp" not in research and "consortium_tmp" not in research

    def test_call_numbers_come_from_titles_and_links(self) -> None:
        portal = {row["call_code"] for row in build("portal", "portal_calls.html").rows}
        assert "FENG.01.01-IP.01-004/26" in portal
        assert "FENX.02.04-IW.01-005/26" in {row["call_code"] for row in build("govpl", "govpl_nfosigw.html").rows}
        # Lower Silesia links carry the number as a slug only: feds1801-ip01-50626-18
        assert "FEDS.18.01-IP.01-506/26" in {row["call_code"] for row in build("xlsx", "xlsx_regionalne.xlsx").rows}

    def test_a_project_number_is_not_a_call_number(self) -> None:
        rows = build("feng", "feng_paih.xlsx").rows
        assert any(row["external_id"] == "FENG.02.24-IP.07-0001/23" for row in rows)
        assert not any(row["call_code"] for row in rows)

    def test_sedia_duplicate_keeps_the_last_record(self) -> None:
        contract = CONTRACTS["sedia"]
        records = parse_records(contract, fixture_bytes("sedia_search.json"))
        repeated = [r["metadata"]["identifier"][0] for r in records]
        duplicate = next(i for i in repeated if repeated.count(i) > 1)
        last = [r for r in records if r["metadata"]["identifier"][0] == duplicate][-1]
        built = build_table(contract.core[0], {"file": file_meta(), "records": records}, 1)
        row = next(r for r in built.rows if r["external_id"] == duplicate)
        assert row["source_status"] == {"31094501": "announced", "31094502": "open", "31094503": "closed"}.get(
            last["metadata"]["status"][0], "unknown"
        )

    def test_regional_summary_rows_are_rejected_not_loaded(self) -> None:
        built = build("xlsx", "xlsx_regionalne.xlsx")
        assert {rejection.reason for rejection in built.rejected} == {"title is empty"}
        assert all(row["region"] for row in built.rows)

    def test_uncleanable_values_become_null_and_are_counted(self) -> None:
        built = build("xlsx", "xlsx_krajowe.xlsx")
        assert built.nulled.get("budget_pln", 0) > 0
        assert any(row["budget_pln"] is None for row in built.rows)
        assert all(row["budget_pln"] is None or row["budget_pln"] > 0 for row in built.rows)

    def test_quarters_become_approximate_dates(self) -> None:
        rows = build("xlsx", "xlsx_krajowe.xlsx").rows + build("feng", "feng_paih.xlsx").rows
        approximate = [row for row in rows if row["approximate_deadline"]]
        assert approximate
        # A month or a quarter spans from the first day to the last second of its last day
        for row in approximate:
            if row["opens_at"]:
                assert row["opens_at"].day == 1
            if row["closes_at"]:
                assert (row["closes_at"] + timedelta(seconds=1)).day == 1

    def test_sme_flag_records_where_it_came_from(self) -> None:
        for source, fixture in (("portal", "portal_calls.html"), ("xlsx", "xlsx_regionalne.xlsx"), ("feng", "feng_harmonogram.xlsx")):
            for row in build(source, fixture).rows:
                assert (row["for_sme"] is None) == (row.get("for_sme_origin") is None)

    def test_portal_listing_says_nothing_about_size_itself(self) -> None:
        # Who may apply comes from the beneficiary lists ingest harvests (silver.call_facet), not from the listing
        rows = build("portal", "portal_calls.html").rows
        assert {(row["for_sme"], row["for_sme_origin"]) for row in rows} == {(None, None)}

    def test_range_in_a_single_cell(self) -> None:
        row = build("govpl", "govpl_mrirw.html").rows[0]
        assert row["opens_at"].isoformat() == "2024-12-09T00:00:00+01:00"
        assert row["closes_at"].isoformat() == "2025-01-10T23:59:59+01:00"

    def test_group_heading_becomes_the_programme(self) -> None:
        rows = build("govpl", "govpl_nfosigw.html").rows
        assert all(row["program"] for row in rows)


class TestRowBuilding:
    def test_required_column_rejects_the_row(self) -> None:
        built = run(spec(required=["name"], clean={"name": ["text"]}), {"name": "A"}, {"name": "  "}, {"name": "C"})
        assert [row["name"] for row in built.rows] == ["A", "C"]
        assert [(r.row_num, r.reason) for r in built.rejected] == [(2, "name is empty")]

    def test_clean_error_nulls_an_optional_column(self) -> None:
        built = run(spec(clean={"amount": ["number"]}), {"name": "A", "amount": "dużo"}, {"name": "B", "amount": "1 200 zł"})
        assert [row["amount"] for row in built.rows] == [None, Decimal("1200")]
        assert built.nulled == {"amount": 1}

    def test_clean_error_rejects_when_the_column_is_required(self) -> None:
        built = run(spec(clean={"amount": ["number"]}, required=["amount"]), {"name": "A", "amount": "dużo"})
        assert not built.rows
        assert built.rejected[0].reason.startswith("amount:")

    def test_rejected_row_keeps_the_original_record(self) -> None:
        record = {"name": "A", "amount": "-5"}
        built = run(spec(clean={"amount": ["number"]}, checks=[{"column": "amount", "min": 0}]), record)
        assert built.rejected[0].payload == record
        assert "below" in built.rejected[0].reason

    def test_max_and_regex_and_gte_checks(self) -> None:
        table = spec(
            map={"name": "@.name", "amount": "@.amount", "od": "@.od", "do": "@.do"},
            clean={"amount": ["number"]},
            checks=[
                {"column": "amount", "max": 100},
                {"column": "name", "regex": "[A-Z]+"},
                {"column": "do", "gte_column": "od"},
            ],
        )
        built = run(
            table,
            {"name": "A", "amount": "50", "od": 1, "do": 2},
            {"name": "B", "amount": "500", "od": 1, "do": 2},
            {"name": "c", "amount": "5", "od": 1, "do": 2},
            {"name": "D", "amount": "5", "od": 3, "do": 2},
        )
        assert [row["name"] for row in built.rows] == ["A"]
        assert len(built.rejected) == 3

    def test_too_many_rejected_rows_quarantine_the_file(self) -> None:
        table = spec(required=["name"], max_reject_ratio=0.3)
        with pytest.raises(RejectedFile, match="2 of 3 rows rejected"):
            run(table, {"name": "A"}, {"name": None}, {"name": None})

    def test_ratio_counts_duplicates_as_good_rows(self) -> None:
        table = spec(required=["name"], max_reject_ratio=0.3, dedup_in_file=True)
        built = run(table, {"name": "A"}, {"name": "A"}, {"name": "A"}, {"name": None})
        assert len(built.rows) == 1 and built.duplicates == 2 and len(built.rejected) == 1

    def test_dedup_keeps_the_last_record_in_the_first_position(self) -> None:
        table = spec(dedup_in_file=True)
        built = run(table, {"name": "A", "amount": 1}, {"name": "B", "amount": 2}, {"name": "A", "amount": 3})
        assert [(row["name"], row["amount"]) for row in built.rows] == [("A", 3), ("B", 2)]
        assert built.duplicates == 1

    def test_without_dedup_duplicates_stay(self) -> None:
        assert len(run(spec(), {"name": "A"}, {"name": "A"}).rows) == 2

    def test_fallback_path_takes_the_first_value_present(self) -> None:
        table = spec(map={"name": ["@.a", "@.b"]})
        assert [row["name"] for row in run(table, {"a": None, "b": "B"}, {"a": "", "b": "B2"}, {"a": "A", "b": "B"}).rows] == [
            "B",
            "B2",
            "A",
        ]

    def test_default_comes_from_the_file_when_the_column_is_empty(self) -> None:
        table = spec(map={"name": "@.name", "url": "@.url"}, defaults={"url": "$.file.source_url"})
        built = run(table, {"name": "A"}, {"name": "B", "url": "https://x.pl"})
        assert [row["url"] for row in built.rows] == ["https://example.test/file", "https://x.pl"]

    def test_default_tries_the_paths_in_order(self) -> None:
        table = spec(map={"name": "@.name", "url": "@.url"}, defaults={"url": ["$.file.page_url", "$.file.source_url"]})
        listed = build_table(
            table, {"file": file_meta() | {"page_url": "https://lista.pl"}, "records": [{"name": "A"}]}, file_id=7
        )
        assert listed.rows[0]["url"] == "https://lista.pl"
        assert run(table, {"name": "A"}).rows[0]["url"] == "https://example.test/file"

    def test_when_must_name_a_column(self) -> None:
        with pytest.raises(ValueError, match="when"):
            _check_spec(spec(map={"name": "@.name"}, derive={"name": {"coalesce": ["name"], "when": {"nope": 1}}}))

    def test_constants_and_value_maps(self) -> None:
        table = spec(
            map={"name": "@.name", "kind": "@.kind"},
            constants={"source": "demo"},
            value_maps={"kind": {"from_column": "kind", "default": "other", "values": {"1": "grant"}}},
        )
        built = run(table, {"name": "A", "kind": "1"}, {"name": "B", "kind": "9"}, {"name": "C"})
        assert [row["kind"] for row in built.rows] == ["grant", "other", "other"]
        assert {row["source"] for row in built.rows} == {"demo"}

    def test_derive_and_scratch(self) -> None:
        table = spec(
            map={"name": "@.name", "id": "@.id"},
            derive={"numer": {"format": "demo:{id}"}},
            scratch=["id"],
        )
        row = run(table, {"name": "A", "id": "42"}).rows[0]
        assert row == {"name": "A", "numer": "demo:42"}

    def test_derive_failure_rejects_the_row(self) -> None:
        table = spec(derive={"d": {"format": "{amount}", "then": ["number"]}}, map={"name": "@.name", "amount": "@.amount"})
        built = run(table, {"name": "A", "amount": "abc"})
        assert built.rejected and built.rejected[0].reason.startswith("d:")

    def test_row_hash_and_file_id(self) -> None:
        table = spec(row_hash_exclude=["amount"], with_file_id=True)
        one, two, three = run(table, {"name": "A", "amount": 1}, {"name": "A", "amount": 2}, {"name": "B", "amount": 1}).rows
        assert one["_row_hash"] == two["_row_hash"] != three["_row_hash"]
        assert one["_file_id"] == 7

    def test_no_hash_without_the_option(self) -> None:
        assert "_row_hash" not in run(spec(), {"name": "A"}).rows[0]

    def test_document_paths_reach_the_file_metadata(self) -> None:
        table = spec(map={"name": "@.name", "run": "$.file.run_id"})
        assert run(table, {"name": "A"}).rows[0]["run"] == "run-1"

    def test_dashed_keys_are_reachable(self) -> None:
        table = spec(map={"name": '@."publication-number"'})
        assert run(table, {"publication-number": "111-2026"}).rows[0]["name"] == "111-2026"


def _core_contract(core: dict[str, Any]) -> dict[str, Any]:
    return {"source": "x", "format": "json", "raw_table": "bronze.x", "raw_mode": "jsonb", "core": [core]}


class TestContractValidation:
    def test_unknown_column_in_clean_is_refused(self) -> None:
        with pytest.raises(ValueError, match="not a column"):
            from app.core.contracts import Contract

            Contract.model_validate(
                {
                    "source": "x",
                    "format": "json",
                    "raw_table": "bronze.xlsx_row",
                    "raw_mode": "jsonb",
                    "core": [
                        {"table": "silver.x", "from": "$.records[*]", "map": {"a": "@.a"}, "clean": {"ghost": ["text"]}}
                    ],
                }
            )

    def test_unknown_key_in_a_contract_is_refused(self) -> None:
        from app.core.contracts import Contract

        with pytest.raises(ValueError):
            Contract.model_validate(
                {"source": "x", "format": "json", "raw_table": "bronze.x", "raw_mode": "jsonb", "passthrough": True, "oops": 1}
            )

    def test_passthrough_excludes_core_and_vice_versa(self) -> None:
        from app.core.contracts import Contract

        base = {"source": "x", "format": "json", "raw_table": "bronze.x", "raw_mode": "jsonb"}
        with pytest.raises(ValueError, match="needs core tables"):
            Contract.model_validate(base)
        with pytest.raises(ValueError, match="cannot have core"):
            Contract.model_validate(
                base | {"passthrough": True, "core": [{"table": "silver.x", "from": "$.r[*]", "map": {"a": "@.a"}}]}
            )

    def test_upsert_needs_event_time(self) -> None:
        from app.core.contracts import Contract

        core = {"table": "silver.x", "from": "$.r[*]", "map": {"a": "@.a"}, "key": ["a"]}
        with pytest.raises(ValueError, match="needs event_time"):
            Contract.model_validate(_core_contract(core))
        with pytest.raises(ValueError, match="not a column"):
            Contract.model_validate(_core_contract(core | {"event_time": "ghost"}))

    def test_insert_if_new_takes_no_event_time(self) -> None:
        from app.core.contracts import Contract

        core = {
            "table": "silver.x",
            "from": "$.r[*]",
            "map": {"a": "@.a"},
            "key": ["a"],
            "load_mode": "insert_if_new",
            "event_time": "a",
        }
        with pytest.raises(ValueError, match="does not take event_time"):
            Contract.model_validate(_core_contract(core))

    def test_unknown_cleaning_step_in_a_contract_is_refused(self) -> None:
        from app.core.contracts import Contract

        with pytest.raises(ValueError, match="unknown cleaning step"):
            Contract.model_validate(
                {
                    "source": "x",
                    "format": "json",
                    "raw_table": "bronze.x",
                    "raw_mode": "jsonb",
                    "core": [{"table": "silver.x", "from": "$.r[*]", "map": {"a": "@.a"}, "clean": {"a": ["magic"]}}],
                }
            )


class TestMatchingFacts:
    """Facts the backend matching reads: applicant kinds and the region a call is open to."""

    def test_national_target_group_becomes_a_list_of_applicant_kinds(self) -> None:
        rows = [row for row in build("xlsx", "xlsx_krajowe.xlsx").rows if row.get("audience")]
        assert rows
        for row in rows:
            assert isinstance(row["audience"], list)
            assert all(isinstance(item, str) and item == item.strip() and item for item in row["audience"])

    def test_feng_applicants_become_audience(self) -> None:
        rows = build("feng", "feng_harmonogram.xlsx").rows
        assert any(row.get("audience") for row in rows)

    @pytest.mark.parametrize(
        ("source", "fixture", "region"),
        [
            ("sedia", "sedia_search.json", "eu"),
            ("feng", "feng_harmonogram.xlsx", "country"),
            ("feng", "feng_paih.xlsx", "country"),
            ("govpl", "govpl_nfosigw.html", "Polska"),
        ],
    )
    def test_source_wide_region_comes_from_the_contract(self, source: str, fixture: str, region: str) -> None:
        assert {row["region"] for row in build(source, fixture).rows} == {region}

    def test_mrirw_keeps_the_voivodeship_of_each_row(self) -> None:
        regions = {row["region"] for row in build("govpl", "govpl_mrirw.html").rows}
        assert "Polska" not in regions
        assert len(regions) > 1
