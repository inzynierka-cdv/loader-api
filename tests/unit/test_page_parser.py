from conftest import fixture_bytes

from app.core.contracts import Contract, HtmlPage, ParserSpec
from app.core.parsers import ParseError, parse_records
from app.core.registry import CONTRACTS

import pytest


def page_contract(**page) -> Contract:
    return Contract(
        source="probe",
        format="html",
        raw_table="bronze.call_page",
        raw_mode="jsonb",
        passthrough=True,
        parser=ParserSpec(page=HtmlPage(**page)),
    )


def test_a_page_is_one_record_with_the_main_text_only() -> None:
    [record] = parse_records(CONTRACTS["call_page"], fixture_bytes("call_page.html"))

    assert record["title"] == "Bony na cyfryzację"
    assert record["text"] == (
        "Bony na cyfryzację\n"
        "\n"
        "Nabór dla mikro, małych i średnich przedsiębiorstw z województwa podlaskiego.\n"
        "\n"
        "Kto może złożyć wniosek\n"
        "\n"
        "• mikroprzedsiębiorstwa\n"
        "• małe przedsiębiorstwa\n"
        "\n"
        "Wysokość wsparcia\n"
        "\n"
        "Minimalna kwota | Maksymalna kwota\n"
        "20 000 zł | 200 000 zł\n"
        "\n"
        "Poziom dofinansowania wynosi do 85% wydatków kwalifikowalnych.\n"
        "Wkład własny co najmniej 15%."
    )


def test_chrome_scripts_and_banners_are_left_out() -> None:
    [record] = parse_records(CONTRACTS["call_page"], fixture_bytes("call_page.html"))
    for noise in ("cookies", "Strona główna", "Udostępnij", "Zobacz też", "©", "dataLayer", "color"):
        assert noise not in record["text"]


def test_without_a_main_element_the_body_is_read() -> None:
    html = "<html><body><div><p>" + "Opis naboru. " * 30 + "</p></div></body></html>"
    [record] = parse_records(page_contract(), html.encode())
    assert record["text"].startswith("Opis naboru.")
    assert record["title"] is None


def test_a_main_element_with_too_little_text_gives_way_to_the_body() -> None:
    html = "<html><body><main>Menu</main><div id='tresc'><p>" + "Treść. " * 50 + "</p></div></body></html>"
    [record] = parse_records(page_contract(), html.encode())
    assert "Treść." in record["text"]


def test_long_text_is_cut_at_a_line() -> None:
    html = "<html><body><main>" + "".join(f"<p>Akapit {i} " + "x" * 50 + "</p>" for i in range(100)) + "</main></body></html>"
    [record] = parse_records(page_contract(max_chars=500), html.encode())
    assert len(record["text"]) <= 500
    assert record["text"].endswith("x")


def test_a_page_without_text_is_rejected() -> None:
    with pytest.raises(ParseError, match="no readable text"):
        parse_records(page_contract(), b"<html><body><script>x()</script></body></html>")


def test_the_title_is_the_heading_of_the_content_not_the_logo() -> None:
    html = (
        "<html><head><title>Portal</title></head><body><div class='logo'><h1>Fundusze Europejskie</h1></div>"
        "<main><h1>Bony na cyfryzację</h1><p>" + "Opis naboru. " * 30 + "</p></main></body></html>"
    )
    [record] = parse_records(page_contract(), html.encode())
    assert record["title"] == "Bony na cyfryzację"


def test_list_items_without_text_leave_no_bare_bullets() -> None:
    html = (
        "<html><body><main><ul><li><i class='icon'></i></li><li><div>Szczegóły</div><div>naboru</div></li></ul>"
        "<p>" + "Opis naboru. " * 30 + "</p></main></body></html>"
    )
    [record] = parse_records(page_contract(), html.encode())
    assert "\n•\n" not in "\n" + record["text"] + "\n"
    assert record["text"].startswith("Szczegóły\nnaboru\n\nOpis naboru.")
