"""Call documents (migration 020, contracts/call_document.yaml): which documents of a page are worth reading, the
list ingest fetches, and the text joined back to the calls.

The titles below are verbatim link titles from live call pages (December 2026); the document in
tests/fixtures/documents/ is a real file such a link led to (see tests/unit/test_office.py).
"""

import hashlib
import uuid

import pytest
from sqlalchemy import Connection, text

from app.core.page_targets import TARGET_LISTS, targets
from app.core.parsers import ParseError, parse_records
from app.core.processing import load_records
from app.core.registry import CONTRACTS
from tests.conftest import file_meta, fixture_bytes, pdf_without_text
from tests.test_call_pages import add_call, land_page

# Podlaskie 14.2: the regulamin, two documents of criteria, an outdated regulamin
PAGE = fixture_bytes("pages/funduszeunijne/gospodarka-wodno-sciekowa-bof.html")
PDF = fixture_bytes("documents/regulamin.pdf")
DOCX = fixture_bytes("documents/regulamin.docx")
CALL_DOCUMENTS = next(target_list for target_list in TARGET_LISTS if target_list.name == "call_document")


def role(conn: Connection, section: str, title: str, file_type: str = "pdf") -> str | None:
    return conn.execute(
        text("SELECT silver.document_role(:section, :title, :file_type)"),
        {"section": section, "title": title, "file_type": file_type},
    ).scalar_one()


@pytest.mark.parametrize(
    ("section", "title", "expected"),
    [
        ("regulation", "Regulamin wyboru projektów", "regulation"),
        ("regulation", "Regulamin naboru_aktualizacja_pazdziernik_2026", "regulation"),
        ("regulation", "Zal_1_Regulamin_wyboru_projektow_4_1_ FESW_04_01_IZ_00_001_25", "regulation"),
        ("regulation", "Zalacznik_do_Uchwaly_3658_26_Regulamin_wyboru_projektow_Osi_Uzdrowiska", "regulation"),
        (
            "regulation",
            "Załącznik nr 2 do uchwały nr CCCVII/6180/2026 ZWL z dnia 30 listopada 2026 r. Regulamin wyboru projektów",
            "regulation",
        ),
        ("regulation", "https://www.fnp.org.pl/images/documents/PDF%20PL/2.Regulamin%20naboru%20do%20Fazy", "regulation"),
        ("regulation", "Regulamin wyboru projektów - aktualny (obowiązuje od 29.10.2026 r.)", "regulation"),
        # Notices and lists of changes, the committee's rules, annexes of the regulamin
        ("regulation", "Komunikat_zmiana_Regulaminu_wyboru_projektow_10_12_2026", None),
        ("regulation", "Zal_2_Wykaz_zmian_w_Regulaminie_wyboru_projektow_FESW_04_01_I_00_001_25", None),
        ("regulation", "Rejestr zmian do Regulaminu", None),
        ("regulation", "Uchwała Zarządu Województwa Małopolskiego nr 2533/26 w sprawie zmiany Regulaminu", None),
        ("regulation", "Załącznik nr 9. Regulamin pracy Komisji Oceny Projektów programu Fundusze Europejskie", None),
        ("regulation", "Regulamin pracy KOP", None),
        ("regulation", "Załączniki do Regulaminu wyboru projektów", None),
        ("regulation", "Załącznik nr 4. Wzór umowy o dofinansowanie", None),
        ("regulation", "UCHWAŁA NR CCCIV/6109/2026 ZARZĄDU WOJEWÓDZTWA LUBELSKIEGO z dnia 20 listopada 2026 r.", None),
        # Criteria: anything in their section, and an annex of criteria among the regulamin's documents
        ("criteria", "Kryteria_formalne_EFRR_2", "criteria"),
        ("criteria", "na stronie FEP 2021-2027", "criteria"),
        ("criteria", "Karta z definicjami kryteriów wyboru projektów", "criteria"),
        ("regulation", "Załącznik nr 1 Kryteria oceny", "criteria"),
        ("regulation", "Załącznik 1 Kryteria wyboru projektów", "criteria"),
        ("criteria", "Komunikat - wyjaśnienie zapisu kryterium", None),
        (
            "regulation",
            "Załącznik nr 7. Oświadczenie dotyczące spełnienia kryterium formalnego nr 2 - wykluczenie",
            None,
        ),
        # Other sections never
        ("application_form", "Wzór wniosku o dofinansowanie", None),
        # gov.pl lists every file under "Materiały": the title's start says what it is (titles from NFOŚiGW pages)
        ("materials", "Regulamin naboru Gospodarka wodno-ściekowa poza granicami aglomeracji", "regulation"),
        ("materials", "2 Regulamin trzeciego naboru Przemysł Energochłonny - OZE", "regulation"),
        ("materials", "03_Regulamin_naboru_ciagłego_pp_7.1.2 pożyczki", "regulation"),
        ("materials", "Regulamin Wyboru Projektów FENX0204-IW01-005_26 zmiana 25.11.2026-JOst", "regulation"),
        ("materials", "4 Program Priorytetowy Przemysł Energochłonny - OZE", "regulation"),
        ("materials", "PP_Edukacja_ekologiczna cz. 2 tekst jednolity", "regulation"),
        ("materials", "Kryteria wyboru przedsięwzięć", "criteria"),
        ("materials", "Załącznik nr 1 do Regulaminu Lista wymaganych załączników do wniosku o dofinansowanie", None),
        ("materials", "zał_2_do_Regulaminu Ogłoszenie", None),
        ("materials", "Ogłoszenie o naborze w programie Gospodarka wodno ściekowa poza granicami aglomeracji", None),
        ("materials", "Zmiany Gospodarka wodno-ściekowa poza granicami aglomeracji 04.10.2026", None),
        ("materials", "3_7 PP pomoc kontekstowa ver 4", None),
        ("materials", "Regulamin pracy KOP", None),
        ("materials", "Wytyczne w zakresie kosztów kwalifikowanych", None),
    ],
)
def test_what_a_listed_document_is_for(conn: Connection, section: str, title: str, expected: str | None) -> None:
    assert role(conn, section, title) == expected


def test_only_pdf_and_docx_are_read(conn: Connection) -> None:
    assert role(conn, "regulation", "Regulamin wyboru projektów", "docx") == "regulation"
    assert role(conn, "regulation", "Regulamin wyboru 1.1", "zip") is None
    assert role(conn, "criteria", "kryteria szczególne", "doc") is None
    assert role(conn, "regulation", "Regulamin naboru", None) is None


def page_url() -> str:
    return f"https://www.funduszeunijne.gov.pl/nabory/test-{uuid.uuid4()}"


def choice(conn: Connection, url: str) -> list[tuple[str, str]]:
    rows = conn.execute(
        text("SELECT role, title FROM silver.v_page_document_choice WHERE url = :u ORDER BY role, ordinal"), {"u": url}
    )
    return [tuple(row) for row in rows]


def register(conn: Connection, url: str, content: bytes, status: str = "RECEIVED") -> int:
    """A file in ops.files as the loader registers one ingest landed from `url`."""
    return conn.execute(
        text(
            "INSERT INTO ops.files (source, bucket, path, generation, sha256, status, landed_at, object_metadata) "
            "VALUES ('call_document', 'test', :p, '1', :sha, :status, clock_timestamp(), "
            "jsonb_build_object('source_url', CAST(:u AS text))) RETURNING id"
        ),
        {"p": str(uuid.uuid4()), "u": url, "sha": hashlib.sha256(content).hexdigest(), "status": status},
    ).scalar_one()


def land_document(conn: Connection, url: str, content: bytes = PDF) -> int:
    contract = CONTRACTS["call_document"]
    file_id = register(conn, url, content)
    records = parse_records(contract, content, url)
    meta = file_meta(file_id) | {"source_url": url, "sha256": hashlib.sha256(content).hexdigest()}
    with conn.begin_nested():
        load_records(conn, file_id, contract, records, meta)
    return file_id


def document_of(conn: Connection, number: str, role: str = "regulation"):
    query = text("SELECT * FROM silver.v_call_document WHERE call_number = :n AND role = :r")
    return conn.execute(query, {"n": number, "r": role}).mappings().all()


def own_documents(page: bytes = PAGE) -> bytes:
    """The page with document links no other page in the database has."""
    return page.replace(b'href="/media/', f'href="/media/test-{uuid.uuid4()}/'.encode())


def documents_of(conn: Connection, url: str) -> list[str]:
    query = text("SELECT doc_url FROM silver.v_page_document_choice WHERE url = :u ORDER BY doc_url")
    return conn.execute(query, {"u": url}).scalars().all()


class TestChoice:
    def test_a_page_gives_its_regulamin_in_force_and_its_criteria(self, conn: Connection) -> None:
        url = page_url()
        land_page(conn, url, PAGE)

        # Not the notice of the change beside the regulamin, nor the regulamin under "Nieaktualne:"
        assert choice(conn, url) == [
            ("criteria", "Kryteria-formalne-EFRR-2"),
            ("criteria", "Kryteria 14.02 Ścieki - Konkurencyjne"),
            ("regulation", "Regulamin_wyboru_projektow_14_2_Godpodarka_wodno_sciekowa_10_12_2026"),
        ]

    def test_a_regulamin_wins_over_the_programme_listed_before_it(self, conn: Connection) -> None:
        url = f"https://www.gov.pl/web/nfosigw/test-{uuid.uuid4()}"
        land_page(conn, url, fixture_bytes("pages/govpl/przestrzen-dla-przyrody-1.html"))

        assert choice(conn, url) == [("regulation", "Regulamin naboru ciągłego pp 4.2 2025")]

    def test_a_page_without_a_regulamin_gives_its_programme(self, conn: Connection) -> None:
        url = f"https://www.gov.pl/web/nfosigw/test-{uuid.uuid4()}"
        page = fixture_bytes("pages/govpl/przestrzen-dla-przyrody-1.html")
        land_page(conn, url, page.replace("Regulamin naboru ciągłego pp 4.2 2025<br/>".encode(), b"Zasady naboru<br/>"))

        assert choice(conn, url) == [("regulation", "Program Priorytetowy Przestrzeń dla przyrody 4.1.1 2026")]

    def test_documents_of_open_calls_are_targets_those_of_closed_ones_are_not(self, conn: Connection) -> None:
        open_page, closed_page, unlinked_page = page_url(), page_url(), page_url()
        add_call(conn, open_page, closes_at="2999-01-01")
        add_call(conn, closed_page, closes_at="2000-01-01")
        for url in (open_page, closed_page, unlinked_page):
            land_page(conn, url, own_documents())

        listed = set(targets(conn, CALL_DOCUMENTS))
        assert len(documents_of(conn, open_page)) == 3
        assert set(documents_of(conn, open_page)) <= listed
        assert not set(documents_of(conn, closed_page)) & listed
        # A page no call links to any more
        assert not set(documents_of(conn, unlinked_page)) & listed


class TestText:
    def test_a_document_lands_under_its_listed_url_and_joins_its_call(self, conn: Connection) -> None:
        url = page_url()
        number = add_call(conn, url)
        land_page(conn, url, own_documents())
        regulamin = conn.execute(
            text("SELECT doc_url FROM silver.v_page_document_choice WHERE url = :u AND role = 'regulation'"), {"u": url}
        ).scalar_one()
        missing = text("SELECT doc_url FROM ops.v_missing_call_documents WHERE page_url = :u")
        assert regulamin in conn.execute(missing, {"u": url}).scalars().all()

        land_document(conn, regulamin)

        [row] = document_of(conn, number)
        assert row["url"] == regulamin
        assert row["sha256"] == hashlib.sha256(PDF).hexdigest()
        assert row["file_type"] == "pdf"
        assert row["text"].startswith("[s. 1]")
        assert row["pages"] >= 1
        assert regulamin not in conn.execute(missing, {"u": url}).scalars().all()

    def test_one_document_under_two_addresses_is_read_once_and_serves_both(self, conn: Connection) -> None:
        first_page, second_page = page_url(), page_url()
        first, second = add_call(conn, first_page), add_call(conn, second_page)
        land_page(conn, first_page, own_documents())
        land_page(conn, second_page, own_documents())
        [first_url], [second_url] = (
            conn.execute(
                text("SELECT doc_url FROM silver.v_page_document_choice WHERE url = :u AND role = 'regulation'"),
                {"u": page},
            ).scalars().all()
            for page in (first_page, second_page)
        )
        land_document(conn, first_url)
        # The same bytes from the second address: the loader skips them as a duplicate but keeps the URL and the hash
        register(conn, second_url, PDF, status="SKIPPED_DUPLICATE")

        assert [row["url"] for row in document_of(conn, first)] == [first_url]
        assert [row["url"] for row in document_of(conn, second)] == [second_url]
        assert document_of(conn, first)[0]["text"] == document_of(conn, second)[0]["text"]
        rows = conn.execute(
            text("SELECT count(*) FROM silver.call_document WHERE sha256 = :s"), {"s": hashlib.sha256(PDF).hexdigest()}
        )
        assert rows.scalar_one() == 1

    def test_an_address_serves_the_content_it_served_last(self, conn: Connection) -> None:
        page = page_url()
        number = add_call(conn, page)
        land_page(conn, page, own_documents())
        regulamin = conn.execute(
            text("SELECT doc_url FROM silver.v_page_document_choice WHERE url = :u AND role = 'regulation'"), {"u": page}
        ).scalar_one()
        land_document(conn, regulamin, DOCX)
        land_document(conn, regulamin, PDF)

        assert [row["file_type"] for row in document_of(conn, number)] == ["pdf"]

    def test_a_document_without_text_is_quarantined_not_loaded_empty(self) -> None:
        with pytest.raises(ParseError, match="scan"):
            parse_records(CONTRACTS["call_document"], pdf_without_text())
