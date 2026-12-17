"""The portal delegates the documents to a gov.pl article, but remains the call's page."""

import uuid

import pytest
from sqlalchemy import Connection, text

from app.core.page_targets import targets
from app.extraction.input import load_inputs, segments
from tests.conftest import fixture_bytes
from tests.test_call_documents import CALL_DOCUMENTS, documents_of, land_document, page_url
from tests.test_call_pages import add_call, land_page, page_of, page_targets

PORTAL = fixture_bytes("pages/funduszeunijne/smart-konsorcja.html")
NCBR = fixture_bytes("pages/govpl/ncbr-smart-example.html")
ORIGINAL = b"https://www.gov.pl/web/ncbr/feng0101-ip01-00426-sciezka-smart-projekty-realizowane-w-konsorcjach"
CODE = b"FENG.01.01-IP.01-004/26"
LATER = "2026-12-03T12:00:00+00:00"


def article_url() -> str:
    return f"https://www.gov.pl/web/ncbr/smart-{uuid.uuid4()}"


def test_smart_round_trip_and_withdrawal(conn: Connection) -> None:
    root, article = page_url(), article_url()
    number = add_call(conn, root)
    portal = PORTAL.replace(ORIGINAL, article.encode())
    land_page(conn, root, portal)
    assert page_targets(conn).count(article) == 1
    assert documents_of(conn, root) == []

    prefix = f"/attachment/{uuid.uuid4()}/"
    land_page(conn, article, NCBR.replace(b"/attachment/", prefix.encode()))
    regulation = f"https://www.gov.pl{prefix}regulation"
    criteria = f"https://www.gov.pl{prefix}criteria"
    assert documents_of(conn, root) == [criteria, regulation]
    assert {criteria, regulation} <= set(targets(conn, CALL_DOCUMENTS))
    assert page_of(conn, number)["url"] == root
    missing = text("SELECT doc_url FROM ops.v_missing_call_documents WHERE page_url = :root")
    assert set(conn.execute(missing, {"root": root}).scalars()) == {criteria, regulation}

    land_document(conn, regulation)
    [item] = load_inputs(conn, [number])
    assert [(s.kind, s.url) for s in segments(item.input_text)[1:]] == [("regulation", regulation)]
    assert conn.execute(missing, {"root": root}).scalars().all() == [criteria]

    # The later portal page keeps its generic link, but withdraws all four document references.
    land_page(conn, root, portal.replace(article.encode(), b"https://example.test/other", 4), LATER)
    assert article not in page_targets(conn)
    assert documents_of(conn, root) == []
    assert not {criteria, regulation} & set(targets(conn, CALL_DOCUMENTS))


@pytest.mark.parametrize("code", [b"", b"FENG.01.01-IP.01-003/26"])
def test_an_article_needs_the_same_official_number(conn: Connection, code: bytes) -> None:
    root, article = page_url(), article_url()
    add_call(conn, root)
    land_page(conn, root, PORTAL.replace(ORIGINAL, article.encode()))
    land_page(conn, article, NCBR.replace(CODE, code))
    assert documents_of(conn, root) == []


def test_do_not_follow_closed_shared_archived_or_untrusted_pages(conn: Connection) -> None:
    shared, closed, archived = article_url(), article_url(), article_url()
    foreign = article_url().replace("gov.pl/", "gov.pl.example.test/")
    for url in (shared, shared, closed, archived, foreign):
        root = page_url()
        add_call(conn, root, closes_at="2000-01-01" if url == closed else None)
        page = PORTAL.replace(ORIGINAL, url.encode())
        if url == archived:
            page = page.replace(b'<a title="undefined"', b'Nieaktualne: <a title="undefined"')
        land_page(conn, root, page)
    assert not {shared, closed, archived, foreign} & set(page_targets(conn))


def test_direct_file_wins_for_its_role_only(conn: Connection) -> None:
    root, article = page_url(), article_url()
    add_call(conn, root)
    portal = PORTAL.replace(ORIGINAL, article.encode())
    heading = b"<h3>Regulamin naboru</h3>"
    land_page(conn, root, portal.replace(heading, heading + b'<a href="/direct.pdf">Regulamin</a>'))
    land_page(conn, article, NCBR)
    assert documents_of(conn, root) == [
        "https://www.funduszeunijne.gov.pl/direct.pdf", "https://www.gov.pl/attachment/criteria",
    ]


def test_two_articles_cannot_compete_for_the_same_role(conn: Connection) -> None:
    root, first, second = page_url(), article_url(), article_url()
    add_call(conn, root)
    land_page(conn, root, PORTAL.replace(ORIGINAL, first.encode(), 1).replace(ORIGINAL, second.encode()))
    land_page(conn, first, NCBR)
    land_page(conn, second, NCBR.replace(b"/attachment/", b"/attachment/another-"))
    assert documents_of(conn, root) == []


def test_a_conflicting_listing_number_vetoes_the_article(conn: Connection) -> None:
    root, article = page_url(), article_url()
    number = add_call(conn, root)
    conn.execute(
        text("UPDATE silver.call SET call_code = 'FENG.01.01-IP.01-003/26' WHERE call_number = :n"),
        {"n": number},
    )
    land_page(conn, root, PORTAL.replace(ORIGINAL, article.encode()))
    land_page(conn, article, NCBR)
    assert article not in page_targets(conn)
    assert documents_of(conn, root) == []
