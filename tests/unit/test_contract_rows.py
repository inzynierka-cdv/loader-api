from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from conftest import file_meta, fixture_bytes

from app.core.contracts import TableSpec, load_contracts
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
        "table": "core.demo",
        "from": "$.records[*]",
        "map": {"nazwa": "@.nazwa", "kwota": "@.kwota"},
        "key": ["nazwa"],
    }
    return TableSpec.model_validate(base | overrides)


def run(table_spec: TableSpec, *records: dict[str, Any]):
    return build_table(table_spec, {"file": file_meta(), "records": list(records)}, file_id=7)


class TestEveryContract:
    def test_all_contracts_load(self) -> None:
        assert sorted(load_contracts()) == ["bzp", "feng", "govpl", "parp_nabory", "portal", "sedia", "ted", "xlsx"]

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
            assert row["numer_naboru"].startswith(f"{source}:")
            assert row["zrodlo"] == source
            assert row["tytul"]
            assert row["ostatni_run_id"] == "run-1"
            assert row["ostatnio_widziany"].isoformat() == "2026-11-22T12:00:00+00:00"
            assert row["_file_id"] == 1
            assert len(row["_row_hash"]) == 64
            if row["nabor_od"] and row["nabor_do"]:
                assert row["nabor_od"] <= row["nabor_do"]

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
        assert row["zamawiajacy_nip"] == "6761067788"
        assert row["zamawiajacy_wojewodztwo"] == "małopolskie"
        assert row["zamawiajacy_kraj"] == "PL"
        assert row["rodzaj_zamowienia"] == "dostawy"
        assert row["cpv_glowny"] == row["cpv_kody"][0]
        assert row["url"].startswith("https://ezamowienia.gov.pl/")
        # `object_id` only feeds the URL
        assert "object_id" not in row

    def test_ted_notice_lists_countries(self) -> None:
        row = build("ted", "ted_notices.json").rows[0]
        assert row["zamawiajacy_kraj"] == "DNK"
        assert isinstance(row["miejsce_wykonania"], list)
        assert row["data_publikacji"].isoformat() == "2019-03-08T00:00:00+01:00"

    def test_sedia_offers_are_in_euro_and_keep_the_source_status(self) -> None:
        rows = build("sedia", "sedia_search.json").rows
        assert {row["waluta"] for row in rows} == {"EUR"}
        assert {row["status_zrodla"] for row in rows} <= {"zapowiedziany", "otwarty", "zamkniety", "nieznany"}

    def test_sedia_duplicate_keeps_the_last_record(self) -> None:
        contract = CONTRACTS["sedia"]
        records = parse_records(contract, fixture_bytes("sedia_search.json"))
        repeated = [r["metadata"]["identifier"][0] for r in records]
        duplicate = next(i for i in repeated if repeated.count(i) > 1)
        last = [r for r in records if r["metadata"]["identifier"][0] == duplicate][-1]
        built = build_table(contract.core[0], {"file": file_meta(), "records": records}, 1)
        row = next(r for r in built.rows if r["identyfikator"] == duplicate)
        assert row["status_zrodla"] == {"31094501": "zapowiedziany", "31094502": "otwarty", "31094503": "zamkniety"}.get(
            last["metadata"]["status"][0], "nieznany"
        )

    def test_regional_summary_rows_are_rejected_not_loaded(self) -> None:
        built = build("xlsx", "xlsx_regionalne.xlsx")
        assert {rejection.reason for rejection in built.rejected} == {"tytul is empty"}
        assert all(row["region"] for row in built.rows)

    def test_uncleanable_values_become_null_and_are_counted(self) -> None:
        built = build("xlsx", "xlsx_krajowe.xlsx")
        assert built.nulled.get("budzet_pln", 0) > 0
        assert any(row["budzet_pln"] is None for row in built.rows)
        assert all(row["budzet_pln"] is None or row["budzet_pln"] > 0 for row in built.rows)

    def test_quarters_become_approximate_dates(self) -> None:
        rows = build("xlsx", "xlsx_krajowe.xlsx").rows + build("feng", "feng_paih.xlsx").rows
        approximate = [row for row in rows if row["termin_przyblizony"]]
        assert approximate
        # A month or a quarter spans from the first day to the last second of its last day
        for row in approximate:
            if row["nabor_od"]:
                assert row["nabor_od"].day == 1
            if row["nabor_do"]:
                assert (row["nabor_do"] + timedelta(seconds=1)).day == 1

    def test_sme_flag_records_where_it_came_from(self) -> None:
        for source, fixture in (("portal", "portal_calls.html"), ("xlsx", "xlsx_regionalne.xlsx"), ("feng", "feng_harmonogram.xlsx")):
            for row in build(source, fixture).rows:
                assert (row["dla_sme"] is None) == (row.get("dla_sme_zrodlo") is None)

    def test_portal_filter_marks_sme_by_the_source_filter(self) -> None:
        assert {row["dla_sme_zrodlo"] for row in build("portal", "portal_calls.html").rows} == {"filtr_zrodla"}

    def test_range_in_a_single_cell(self) -> None:
        row = build("govpl", "govpl_mrirw.html").rows[0]
        assert row["nabor_od"].isoformat() == "2024-12-09T00:00:00+01:00"
        assert row["nabor_do"].isoformat() == "2025-01-10T23:59:59+01:00"

    def test_group_heading_becomes_the_programme(self) -> None:
        rows = build("govpl", "govpl_nfosigw.html").rows
        assert all(row["program"] for row in rows)


class TestRowBuilding:
    def test_required_column_rejects_the_row(self) -> None:
        built = run(spec(required=["nazwa"], clean={"nazwa": ["text"]}), {"nazwa": "A"}, {"nazwa": "  "}, {"nazwa": "C"})
        assert [row["nazwa"] for row in built.rows] == ["A", "C"]
        assert [(r.row_num, r.reason) for r in built.rejected] == [(2, "nazwa is empty")]

    def test_clean_error_nulls_an_optional_column(self) -> None:
        built = run(spec(clean={"kwota": ["number"]}), {"nazwa": "A", "kwota": "dużo"}, {"nazwa": "B", "kwota": "1 200 zł"})
        assert [row["kwota"] for row in built.rows] == [None, Decimal("1200")]
        assert built.nulled == {"kwota": 1}

    def test_clean_error_rejects_when_the_column_is_required(self) -> None:
        built = run(spec(clean={"kwota": ["number"]}, required=["kwota"]), {"nazwa": "A", "kwota": "dużo"})
        assert not built.rows
        assert built.rejected[0].reason.startswith("kwota:")

    def test_rejected_row_keeps_the_original_record(self) -> None:
        record = {"nazwa": "A", "kwota": "-5"}
        built = run(spec(clean={"kwota": ["number"]}, checks=[{"column": "kwota", "min": 0}]), record)
        assert built.rejected[0].payload == record
        assert "below" in built.rejected[0].reason

    def test_max_and_regex_and_gte_checks(self) -> None:
        table = spec(
            map={"nazwa": "@.nazwa", "kwota": "@.kwota", "od": "@.od", "do": "@.do"},
            clean={"kwota": ["number"]},
            checks=[
                {"column": "kwota", "max": 100},
                {"column": "nazwa", "regex": "[A-Z]+"},
                {"column": "do", "gte_column": "od"},
            ],
        )
        built = run(
            table,
            {"nazwa": "A", "kwota": "50", "od": 1, "do": 2},
            {"nazwa": "B", "kwota": "500", "od": 1, "do": 2},
            {"nazwa": "c", "kwota": "5", "od": 1, "do": 2},
            {"nazwa": "D", "kwota": "5", "od": 3, "do": 2},
        )
        assert [row["nazwa"] for row in built.rows] == ["A"]
        assert len(built.rejected) == 3

    def test_too_many_rejected_rows_quarantine_the_file(self) -> None:
        table = spec(required=["nazwa"], max_reject_ratio=0.3)
        with pytest.raises(RejectedFile, match="2 of 3 rows rejected"):
            run(table, {"nazwa": "A"}, {"nazwa": None}, {"nazwa": None})

    def test_ratio_counts_duplicates_as_good_rows(self) -> None:
        table = spec(required=["nazwa"], max_reject_ratio=0.3, dedup_in_file=True)
        built = run(table, {"nazwa": "A"}, {"nazwa": "A"}, {"nazwa": "A"}, {"nazwa": None})
        assert len(built.rows) == 1 and built.duplicates == 2 and len(built.rejected) == 1

    def test_dedup_keeps_the_last_record_in_the_first_position(self) -> None:
        table = spec(dedup_in_file=True)
        built = run(table, {"nazwa": "A", "kwota": 1}, {"nazwa": "B", "kwota": 2}, {"nazwa": "A", "kwota": 3})
        assert [(row["nazwa"], row["kwota"]) for row in built.rows] == [("A", 3), ("B", 2)]
        assert built.duplicates == 1

    def test_without_dedup_duplicates_stay(self) -> None:
        assert len(run(spec(), {"nazwa": "A"}, {"nazwa": "A"}).rows) == 2

    def test_fallback_path_takes_the_first_value_present(self) -> None:
        table = spec(map={"nazwa": ["@.a", "@.b"]})
        assert [row["nazwa"] for row in run(table, {"a": None, "b": "B"}, {"a": "", "b": "B2"}, {"a": "A", "b": "B"}).rows] == [
            "B",
            "B2",
            "A",
        ]

    def test_default_comes_from_the_file_when_the_column_is_empty(self) -> None:
        table = spec(map={"nazwa": "@.nazwa", "url": "@.url"}, defaults={"url": "$.file.source_url"})
        built = run(table, {"nazwa": "A"}, {"nazwa": "B", "url": "https://x.pl"})
        assert [row["url"] for row in built.rows] == ["https://example.test/file", "https://x.pl"]

    def test_constants_and_value_maps(self) -> None:
        table = spec(
            map={"nazwa": "@.nazwa", "typ": "@.typ"},
            constants={"zrodlo": "demo"},
            value_maps={"typ": {"from_column": "typ", "default": "inne", "values": {"1": "dotacja"}}},
        )
        built = run(table, {"nazwa": "A", "typ": "1"}, {"nazwa": "B", "typ": "9"}, {"nazwa": "C"})
        assert [row["typ"] for row in built.rows] == ["dotacja", "inne", "inne"]
        assert {row["zrodlo"] for row in built.rows} == {"demo"}

    def test_derive_and_scratch(self) -> None:
        table = spec(
            map={"nazwa": "@.nazwa", "id": "@.id"},
            derive={"numer": {"format": "demo:{id}"}},
            scratch=["id"],
        )
        row = run(table, {"nazwa": "A", "id": "42"}).rows[0]
        assert row == {"nazwa": "A", "numer": "demo:42"}

    def test_derive_failure_rejects_the_row(self) -> None:
        table = spec(derive={"d": {"format": "{kwota}", "then": ["number"]}}, map={"nazwa": "@.nazwa", "kwota": "@.kwota"})
        built = run(table, {"nazwa": "A", "kwota": "abc"})
        assert built.rejected and built.rejected[0].reason.startswith("d:")

    def test_row_hash_and_file_id(self) -> None:
        table = spec(row_hash_exclude=["kwota"], with_file_id=True)
        one, two, three = run(table, {"nazwa": "A", "kwota": 1}, {"nazwa": "A", "kwota": 2}, {"nazwa": "B", "kwota": 1}).rows
        assert one["_row_hash"] == two["_row_hash"] != three["_row_hash"]
        assert one["_file_id"] == 7

    def test_no_hash_without_the_option(self) -> None:
        assert "_row_hash" not in run(spec(), {"nazwa": "A"}).rows[0]

    def test_document_paths_reach_the_file_metadata(self) -> None:
        table = spec(map={"nazwa": "@.nazwa", "run": "$.file.run_id"})
        assert run(table, {"nazwa": "A"}).rows[0]["run"] == "run-1"

    def test_dashed_keys_are_reachable(self) -> None:
        table = spec(map={"nazwa": '@."publication-number"'})
        assert run(table, {"publication-number": "111-2026"}).rows[0]["nazwa"] == "111-2026"


class TestContractValidation:
    def test_unknown_column_in_clean_is_refused(self) -> None:
        with pytest.raises(ValueError, match="not a column"):
            from app.core.contracts import Contract

            Contract.model_validate(
                {
                    "source": "x",
                    "format": "json",
                    "raw_table": "raw.xlsx_row",
                    "raw_mode": "jsonb",
                    "core": [
                        {"table": "core.x", "from": "$.records[*]", "map": {"a": "@.a"}, "clean": {"ghost": ["text"]}}
                    ],
                }
            )

    def test_unknown_key_in_a_contract_is_refused(self) -> None:
        from app.core.contracts import Contract

        with pytest.raises(ValueError):
            Contract.model_validate(
                {"source": "x", "format": "json", "raw_table": "raw.x", "raw_mode": "jsonb", "passthrough": True, "oops": 1}
            )

    def test_passthrough_excludes_core_and_vice_versa(self) -> None:
        from app.core.contracts import Contract

        base = {"source": "x", "format": "json", "raw_table": "raw.x", "raw_mode": "jsonb"}
        with pytest.raises(ValueError, match="needs core tables"):
            Contract.model_validate(base)
        with pytest.raises(ValueError, match="cannot have core"):
            Contract.model_validate(
                base | {"passthrough": True, "core": [{"table": "core.x", "from": "$.r[*]", "map": {"a": "@.a"}}]}
            )

    def test_unknown_cleaning_step_in_a_contract_is_refused(self) -> None:
        from app.core.contracts import Contract

        with pytest.raises(ValueError, match="unknown cleaning step"):
            Contract.model_validate(
                {
                    "source": "x",
                    "format": "json",
                    "raw_table": "raw.x",
                    "raw_mode": "jsonb",
                    "core": [{"table": "core.x", "from": "$.r[*]", "map": {"a": "@.a"}, "clean": {"a": ["magic"]}}],
                }
            )
