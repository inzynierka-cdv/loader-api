import io

import pytest
from conftest import fixture_bytes, jsonl
from openpyxl import Workbook

from app.core.contracts import Contract, ParserSpec
from app.core.parsers import ParseError, parse_records
from app.core.parsers.layouts import match_layout, normalise_header
from app.core.registry import CONTRACTS


def raw_contract(format: str, **parser) -> Contract:
    """A contract that only parses: `passthrough` needs no core tables."""
    return Contract(
        source="probe",
        format=format,
        raw_table="bronze.xlsx_row",
        raw_mode="jsonb",
        passthrough=True,
        parser=ParserSpec(**parser),
    )


def workbook(*sheets: tuple[str, list[list]]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets:
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


class TestJson:
    def test_records_path(self) -> None:
        records = parse_records(CONTRACTS["sedia"], fixture_bytes("sedia_search.json"))
        assert len(records) == 12
        assert all("metadata" in record for record in records)

    def test_top_level_array(self) -> None:
        records = parse_records(CONTRACTS["bzp"], fixture_bytes("bzp_notices.json"))
        assert len(records) == 6

    def test_nested_records_path(self) -> None:
        assert len(parse_records(CONTRACTS["ted"], fixture_bytes("ted_notices.json"))) == 12

    def test_single_document_without_path_is_one_record(self) -> None:
        assert parse_records(raw_contract("json"), b'{"a": 1}') == [{"a": 1}]

    def test_invalid_json(self) -> None:
        with pytest.raises(ParseError, match="Invalid JSON"):
            parse_records(CONTRACTS["sedia"], b"{not json")

    def test_not_utf8(self) -> None:
        with pytest.raises(ParseError, match="UTF-8"):
            parse_records(CONTRACTS["sedia"], "{}".encode("utf-16"))

    def test_record_that_is_not_an_object(self) -> None:
        with pytest.raises(ParseError, match="expected an object"):
            parse_records(raw_contract("json"), b"[1, 2]")

    def test_utf8_bom_is_accepted(self) -> None:
        assert parse_records(raw_contract("json"), b'\xef\xbb\xbf{"a": 1}') == [{"a": 1}]


class TestJsonl:
    def test_one_record_per_line_and_blank_lines_skipped(self) -> None:
        content = jsonl({"a": 1}, {"a": 2}) + b"\n\n"
        assert parse_records(raw_contract("jsonl"), content) == [{"a": 1}, {"a": 2}]

    def test_bad_line_is_named(self) -> None:
        with pytest.raises(ParseError, match="line 2"):
            parse_records(raw_contract("jsonl"), b'{"a": 1}\n{oops\n')


class TestCsv:
    def test_header_and_delimiter(self) -> None:
        contract = raw_contract("csv", delimiter=";")
        records = parse_records(contract, "name;amount\nAla;10\n;\nKot;20\n".encode())
        assert records == [{"_row": 2, "name": "Ala", "amount": "10"}, {"_row": 4, "name": "Kot", "amount": "20"}]

    def test_empty_file(self) -> None:
        with pytest.raises(ParseError, match="empty"):
            parse_records(raw_contract("csv"), b"")

    def test_other_encoding(self) -> None:
        contract = raw_contract("csv", encoding="cp1250", delimiter=";")
        assert parse_records(contract, "tytuł\nŁódź\n".encode("cp1250"))[0]["tytuł"] == "Łódź"


class TestLayouts:
    LAYOUTS = CONTRACTS["xlsx"].parser.layouts

    def test_header_is_normalised(self) -> None:
        assert normalise_header("  Nr\u00a0 działania\n") == normalise_header("nr działania")

    def test_first_layout_with_all_required_columns_wins(self) -> None:
        header = ["Lp", "Nr działania", "Nazwa działania", "Program", "Tryb naboru", "Data rozpoczęcia"]
        layout, positions = match_layout(header, self.LAYOUTS)
        assert layout.name == "national"
        assert positions["name"] == 2

    def test_no_match(self) -> None:
        assert match_layout(["a", "b"], self.LAYOUTS) is None


class TestXlsx:
    def test_national_programmes(self) -> None:
        records = parse_records(CONTRACTS["xlsx"], fixture_bytes("xlsx_krajowe.xlsx"))
        assert len(records) == 71
        assert {record["_layout"] for record in records} == {"national"}
        assert all(record["name"] for record in records)

    def test_regional_programmes_name_the_voivodeship_after_the_sheet(self) -> None:
        records = parse_records(CONTRACTS["xlsx"], fixture_bytes("xlsx_regionalne.xlsx"))
        assert {record["_layout"] for record in records} == {"regional"}
        assert len({record["region"] for record in records}) > 5
        assert {record["program"] for record in records} == {"Regional programmes"}

    def test_row_numbers_point_at_the_sheet(self) -> None:
        records = parse_records(CONTRACTS["xlsx"], fixture_bytes("xlsx_krajowe.xlsx"))
        assert all(record["_row"] > 1 for record in records)
        assert len({(record["_sheet"], record["_row"]) for record in records}) == len(records)

    def test_dates_are_json_safe(self) -> None:
        records = parse_records(CONTRACTS["xlsx"], fixture_bytes("xlsx_krajowe.xlsx"))
        assert any(isinstance(record["date_from"], str) and record["date_from"][:2] == "20" for record in records)

    def test_feng_schedules(self) -> None:
        for name in ("feng_harmonogram.xlsx", "feng_paih.xlsx"):
            assert parse_records(CONTRACTS["feng"], fixture_bytes(name))

    def test_workbook_without_a_known_header(self) -> None:
        content = workbook(("Arkusz", [["foo", "bar"], [1, 2]]))
        with pytest.raises(ParseError, match="No worksheet matches"):
            parse_records(CONTRACTS["xlsx"], content)

    def test_not_a_workbook(self) -> None:
        with pytest.raises(ParseError, match="XLSX"):
            parse_records(CONTRACTS["xlsx"], b"this is not a zip file")

    def test_sheets_without_the_header_are_skipped_but_one_match_is_enough(self) -> None:
        header = ["Nr działania", "Nazwa działania", "Program", "Tryb naboru", "Data rozpoczęcia"]
        content = workbook(
            ("Legenda", [["objaśnienia"]]),
            ("Dane", [header, ["1.1", "Nabór A", "FENG", "konkurs", "2026-12-01"], [None] * 5]),
        )
        records = parse_records(CONTRACTS["xlsx"], content)
        assert [record["name"] for record in records] == ["Nabór A"]

    def test_header_may_sit_below_a_title_row(self) -> None:
        header = ["Nr działania", "Nazwa działania", "Program", "Tryb naboru", "Data rozpoczęcia"]
        content = workbook(("Dane", [["Harmonogram naborów"], [], header, ["1.1", "Nabór A", "FENG", "konkurs", "x"]]))
        assert parse_records(CONTRACTS["xlsx"], content)[0]["_row"] == 4


class TestHtml:
    def test_items_by_css_selector(self) -> None:
        records = parse_records(CONTRACTS["portal"], fixture_bytes("portal_calls.html"))
        assert len(records) == 10
        assert all(record["title"] for record in records)

    def test_tables_with_group_rows(self) -> None:
        records = parse_records(CONTRACTS["govpl"], fixture_bytes("govpl_nfosigw.html"))
        assert len(records) == 38
        assert {record["_layout"] for record in records} == {"nfosigw"}
        # A heading row (priority number and name only) becomes the group of the rows below it
        assert all(record["group_heading"] for record in records)

    def test_table_with_one_row_per_voivodeship(self) -> None:
        records = parse_records(CONTRACTS["govpl"], fixture_bytes("govpl_mrirw.html"))
        assert len(records) == 24
        assert {record["_layout"] for record in records} == {"mrirw"}

    def test_page_without_matching_content(self) -> None:
        with pytest.raises(ParseError):
            parse_records(CONTRACTS["govpl"], b"<html><body><p>Strona w budowie</p></body></html>")


def test_xlsx_reads_hidden_link_and_keeps_date_label():
    records = parse_records(CONTRACTS["xlsx"], fixture_bytes("xlsx_regionalne.xlsx"))
    row = next(r for r in records if r["_sheet"] == "Wielkopolskie" and r["_row"] == 2)
    assert row["link"].startswith("https://funduszeue.wielkopolskie.pl/nabory/dzialanie-613-")
    assert row["_link_label"].startswith("2026-09-04")


def test_shared_hyperlink_is_retained_without_merging_rounds():
    rows = parse_records(CONTRACTS["feng"], fixture_bytes("feng_paih.xlsx"))
    repeated = [r for r in rows if r["_row"] in (11, 12)]
    assert len(repeated) == 2
    for row in repeated:
        assert row["_link_target"] == "https://www.gov.pl/web/innostart"
        assert row["link"] != row["_link_target"]


def test_unknown_nonempty_sheet_is_reported(caplog):
    content = workbook(("Changed", [["unknown header"]]), ("Empty", []))
    with pytest.raises(ParseError):
        parse_records(CONTRACTS["xlsx"], content)
    assert "Changed" in caplog.text and "Empty" not in caplog.text
