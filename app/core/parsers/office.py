"""Documents (PDF, DOCX) as one record each: the text, in reading order, for the model and for the quotes it gives.

The format comes from the file's own bytes, not from its name or the server's Content-Type. PDF text carries page
markers (`[s. 3]`), so a quote can be found on its page. DOCX is read straight from word/document.xml: paragraphs
and tables in the order of the body, a table row as its cells joined by ` | `; headers, footers and deleted text
are left out.

A file without the text a reader can use is rejected, never loaded empty: a scan (no text layer), a PDF with a
password, a damaged file. The file goes to quarantine with the reason.
"""

import io
import re
import unicodedata
import zipfile
from collections.abc import Iterator

from lxml import etree
from pypdf import PdfReader

from app.core.contracts import Contract, DocumentSpec
from app.core.parsers.base import ParseError, Record

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
LETTER = re.compile(r"[^\W\d_]")
# Characters Postgres text cannot hold or that only break lines up (NUL, soft hyphen, zero-width)
INVISIBLE = re.compile("[\x00­​‌‍﻿]")
SPACES = re.compile(r"[ \t   ]+")
# Glyphs of the Symbol and Wingdings fonts, which PDFs and Word give in the private use area: list markers above all
# (" treści zamieszczone", " art. 207 ust. 4"). Only those whose meaning is certain; the rest stay.
SYMBOL_GLYPHS = str.maketrans({
    "": " ",
    "": "-",
    "": "•",
    "": "▪",
    "": "➢",
    "": "→",
    "": "✓",
})


def parse_document(contract: Contract, content: bytes, url: str | None = None) -> Iterator[Record]:
    spec = contract.parser.document or DocumentSpec()
    if content.startswith(b"%PDF"):
        record = _pdf(content, spec)
    elif content.startswith(b"PK\x03\x04"):
        record = _docx(content, spec)
    else:
        raise ParseError("Neither a PDF nor a DOCX file")
    text = record["text"]
    if len(text) > spec.max_chars:
        raise ParseError(f"{len(text)} characters of text, the limit is {spec.max_chars}")
    pages = record["pages"] or 1
    if len(LETTER.findall(text)) < spec.min_letters_per_page * pages:
        raise ParseError(f"Almost no text in {record['file_type']} of {pages} page(s): a scan without a text layer?")
    yield record


def _pdf(content: bytes, spec: DocumentSpec) -> Record:
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted and not reader.decrypt(""):
            # An empty user password only restricts copying; any other needs the password
            raise ParseError("PDF protected with a password")
        count = len(reader.pages)
        if count == 0:
            raise ParseError("Unreadable PDF: no pages")
        if count > spec.max_pages:
            raise ParseError(f"PDF of {count} pages, the limit is {spec.max_pages}")
        texts = [f"[s. {number}]\n{_tidy(page.extract_text() or '')}" for number, page in enumerate(reader.pages, 1)]
    except ParseError:
        raise
    except Exception as error:  # noqa: BLE001 - pypdf raises many kinds on a damaged or unsupported file
        raise ParseError(f"Unreadable PDF: {type(error).__name__}: {error}") from error
    return {"file_type": "pdf", "pages": count, "text": "\n\n".join(texts).strip()}


def _docx(content: bytes, spec: DocumentSpec) -> Record:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            info = archive.getinfo("word/document.xml")
            # The size the archive declares, checked before inflating: a small file can unpack to gigabytes
            if info.file_size > spec.max_xml_bytes:
                raise ParseError(f"word/document.xml of {info.file_size} bytes, the limit is {spec.max_xml_bytes}")
            xml = archive.read(info)
    except KeyError as error:
        raise ParseError("A ZIP without word/document.xml: not a Word document") from error
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError) as error:
        raise ParseError(f"Unreadable DOCX: {error}") from error
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    try:
        root = etree.fromstring(xml, parser)
    except etree.XMLSyntaxError as error:
        raise ParseError(f"Unreadable DOCX: {error}") from error
    body = root.find(f"{W}body")
    if body is None:
        raise ParseError("DOCX without a document body")
    blocks = [_tidy(block) for block in _blocks(body)]
    return {"file_type": "docx", "pages": None, "text": "\n".join(block for block in blocks if block)}


def _blocks(body: etree._Element) -> Iterator[str]:
    for element in body:
        if element.tag == f"{W}p":
            yield _paragraph(element)
        elif element.tag == f"{W}tbl":
            yield from _table(element)
        else:
            # Content controls and the like wrap ordinary paragraphs and tables
            content = element.find(f"{W}sdtContent")
            if content is not None:
                yield from _blocks(content)


def _table(table: etree._Element) -> Iterator[str]:
    for row in table.findall(f"{W}tr"):
        cells = [" ".join(filter(None, (_paragraph(p) for p in cell.iter(f"{W}p")))) for cell in row.findall(f"{W}tc")]
        yield " | ".join(cell for cell in cells if cell.strip())


def _paragraph(paragraph: etree._Element) -> str:
    parts = []
    for node in paragraph.iter(f"{W}t", f"{W}tab", f"{W}br", f"{W}cr", f"{W}noBreakHyphen"):
        if node.tag == f"{W}t":
            parts.append(node.text or "")
        elif node.tag == f"{W}noBreakHyphen":
            parts.append("-")
        else:
            parts.append(" " if node.tag == f"{W}tab" else "\n")
    return "".join(parts)


def _tidy(text: str) -> str:
    """NFC, list markers of symbol fonts as characters, no invisible ones, single spaces, no blank lines."""
    text = INVISIBLE.sub("", unicodedata.normalize("NFC", text).translate(SYMBOL_GLYPHS))
    lines = (SPACES.sub(" ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)
