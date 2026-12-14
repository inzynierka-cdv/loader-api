"""The document parser (app/core/parsers/office.py) on real files and on the ways a file goes wrong.

tests/fixtures/documents/ holds documents as the links of call pages on funduszeunijne.gov.pl served them in December
2026, unchanged:
* regulamin.pdf: Łódzkie 8.8, the detailed regulamin (funduszeue.lodzkie.pl, regulamin-szczegolowy-feld.08.08_001-26);
* regulamin.docx: FENX.05.07, CUPT's regulamin with a table of definitions (cupt.gov.pl, regulamin-fenx-05-07-001_138).
Of the 224 documents fetched then, none was a scan; a PDF without a text layer is made here instead.
"""

import io
import zipfile

import pytest
from conftest import fixture_bytes, pdf_without_text

from app.core.contracts import DocumentSpec
from app.core.parsers import ParseError, parse_records
from app.core.registry import CONTRACTS

CONTRACT = CONTRACTS["call_document"]
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def read(content: bytes) -> dict:
    [record] = parse_records(CONTRACT, content)
    return record


def docx(body: str, **members: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", f"<w:document {W}><w:body>{body}</w:body></w:document>")
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def paragraph(text: str) -> str:
    return f"<w:p><w:r><w:t xml:space='preserve'>{text}</w:t></w:r></w:p>"


FILLER = paragraph("Wnioskodawcą może być mikro, małe lub średnie przedsiębiorstwo prowadzące działalność gospodarczą.")


class TestRealFiles:
    def test_a_pdf_gives_its_pages_in_order_with_markers(self) -> None:
        record = read(fixture_bytes("documents/regulamin.pdf"))

        assert record["file_type"] == "pdf"
        assert record["pages"] > 1
        assert record["text"].startswith("[s. 1]\n")
        markers = [f"[s. {n}]" for n in range(1, record["pages"] + 1)]
        positions = [record["text"].index(marker) for marker in markers]
        assert positions == sorted(positions)
        assert "Szczegółowy Regulamin wyboru projektów" in record["text"]
        # Symbol-font list markers come out as characters
        assert "" not in record["text"] and "" not in record["text"]

    def test_a_docx_gives_its_paragraphs_and_tables(self) -> None:
        record = read(fixture_bytes("documents/regulamin.docx"))

        assert record["file_type"] == "docx"
        assert record["pages"] is None
        assert record["text"].startswith("REGULAMIN WYBORU PROJEKTÓW\n")
        # The table of definitions: one row per term
        assert "\nCUPT | Centrum Unijnych Projektów Transportowych" in record["text"]

    def test_a_pdf_without_a_text_layer_is_rejected(self) -> None:
        with pytest.raises(ParseError, match="scan"):
            read(pdf_without_text())


class TestDocx:
    def test_body_order_tables_as_rows_and_no_deleted_text(self) -> None:
        body = (
            paragraph("§ 1. Kto może złożyć wniosek")
            + "<w:tbl><w:tr><w:tc>" + paragraph("Wielkość") + "</w:tc><w:tc>" + paragraph("Poziom") + "</w:tc></w:tr>"
            + "<w:tr><w:tc>" + paragraph("mikro") + "</w:tc><w:tc>" + paragraph("70%") + "</w:tc></w:tr></w:tbl>"
            + "<w:p><w:r><w:t>ze</w:t></w:r><w:del><w:r><w:delText>skreślone</w:delText></w:r></w:del>"
            + "<w:r><w:tab/><w:t>zmianą</w:t><w:br/><w:t>druga linia</w:t></w:r></w:p>"
            + "<w:sdt><w:sdtContent>" + paragraph("w kontrolce") + "</w:sdtContent></w:sdt>"
            + FILLER
        )
        text = read(docx(body))["text"]

        assert text.split("\n")[:6] == [
            "§ 1. Kto może złożyć wniosek",
            "Wielkość | Poziom",
            "mikro | 70%",
            "ze zmianą",
            "druga linia",
            "w kontrolce",
        ]
        assert "skreślone" not in text

    def test_entities_are_not_resolved(self) -> None:
        # An XML entity pointing at a file must not pull the file in
        xml = (
            '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
            f"<w:document {W}><w:body>{paragraph('&x;')}{FILLER}</w:body></w:document>"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", xml)
        record = read(buffer.getvalue())
        assert "root:" not in record["text"]

    def test_a_zip_that_is_no_word_document_is_rejected(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("xl/workbook.xml", "<x/>")
        with pytest.raises(ParseError, match="not a Word document"):
            read(buffer.getvalue())

    def test_the_declared_size_is_checked_before_inflating(self) -> None:
        limits = DocumentSpec(max_xml_bytes=1000)
        contract = CONTRACT.model_copy(update={"parser": CONTRACT.parser.model_copy(update={"document": limits})})
        bomb = docx(paragraph("a" * 5000))
        with pytest.raises(ParseError, match="limit is 1000"):
            parse_records(contract, bomb)


class TestRejected:
    @pytest.mark.parametrize(
        ("content", "reason"),
        [
            (b"<html>Not found</html>", "Neither a PDF nor a DOCX"),
            (b"%PDF-1.7 broken", "Unreadable PDF"),
            (b"PK\x03\x04 broken", "Unreadable DOCX"),
        ],
    )
    def test_what_cannot_be_read(self, content: bytes, reason: str) -> None:
        with pytest.raises(ParseError, match=reason):
            read(content)

    def test_a_document_with_almost_no_text(self) -> None:
        with pytest.raises(ParseError, match="scan"):
            read(docx(paragraph("Strona 1")))
