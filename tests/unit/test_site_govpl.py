"""The reader of www.gov.pl call pages (app/core/parsers/sites/govpl.py).

The NCBR example is synthetic. The NFOŚiGW pages were saved from the portal in December 2026:
* fenx0101-niekonkurencyjny: FENX.01.01-IW.01-001/26, non-competitive, the window in the FE announcement's sentences;
* fenx0204-renaturyzacja: FENX.02.04-IW.01-006/26, sections as bold "name: value" lines;
* gospodarka-wodno-sciekowa: a priority programme of NFOŚiGW's own, no call number, a list of materials;
* przemysl-energochlonny: the third call of a programme for companies, numbered materials;
* przestrzen-dla-przyrody-1: the programme listed before the regulamin, a budget in national and EU parts;
* aktualnosc-ciezarowki: a news item about a call, not the call's page.
"""

from typing import Any

from conftest import fixture_bytes

from app.core.parsers import parse_records
from app.core.registry import CONTRACTS

SITE = "https://www.gov.pl/web/nfosigw/"


def read(name: str, url: str | None = None) -> dict[str, Any]:
    [record] = parse_records(CONTRACTS["call_page"], fixture_bytes(f"pages/govpl/{name}.html"), url or SITE + name)
    return record


def facts(record: dict[str, Any]) -> dict[str, str]:
    return {fact["field"]: fact["value"] for fact in record["facts"] if fact["ordinal"] == 1}


def test_smart_portal_links_lead_to_one_article_with_the_same_call_number() -> None:
    [portal] = parse_records(
        CONTRACTS["call_page"], fixture_bytes("pages/funduszeunijne/smart-konsorcja.html"),
        "https://www.funduszeunijne.gov.pl/nabory/smart/",
    )
    [article] = {d["url"] for d in portal["documents"]}
    ncbr = read("ncbr-smart-example", url=article)
    assert facts(ncbr)["call_code"] == facts(portal)["call_code"] == "FENG.01.01-IP.01-004/26"
    assert [(d["url"], d["file_type"]) for d in ncbr["documents"]] == [
        ("https://www.gov.pl/attachment/regulation", "pdf"),
        ("https://www.gov.pl/attachment/criteria", "pdf"),
        ("https://www.gov.pl/attachment/form", "docx"),
    ]


def test_a_page_on_the_portal_gets_its_reader_and_the_same_text() -> None:
    on_site = read("gospodarka-wodno-sciekowa")
    elsewhere = read("gospodarka-wodno-sciekowa", url="https://example.test/nabor")

    assert on_site["site"] == "govpl"
    assert "site" not in elsewhere and "facts" not in elsewhere
    assert (on_site["title"], on_site["text"]) == (elsewhere["title"], elsewhere["text"])
    # The portal without "www." is the same portal
    assert read("gospodarka-wodno-sciekowa", url="https://gov.pl/web/nfosigw/x")["site"] == "govpl"


def test_an_fe_call_gives_its_number_its_mode_and_its_window() -> None:
    found = facts(read("fenx0101-niekonkurencyjny"))
    assert found["call_code"] == "FENX.01.01-IW.01-001/26"
    assert found["selection_mode"] == "non_competitive"
    assert (found["opens_at"], found["closes_at"]) == ("2026-10-19", "2027-01-31")
    assert (found["budget"], found["budget_pln"]) == ("160 000 000,00 PLN", "160000000.00")


def test_a_section_written_as_one_bold_line_with_its_value() -> None:
    found = facts(read("fenx0204-renaturyzacja"))
    assert found["call_code"] == "FENX.02.04-IW.01-006/26"
    assert found["who_may_apply"].startswith("Do naboru mogą przystąpić następujące podmioty:\n1 - Regionalna Dyrekcja")
    assert found["what_for"].startswith("Przedmiotem naboru jest wybór do dofinansowania projektów")
    assert found["max_funding_pct"] == "100"
    assert (found["budget"], found["budget_pln"]) == ("26 000 000 PLN", "26000000")


def test_a_programme_of_its_own_gives_its_sections_but_no_number() -> None:
    found = facts(read("gospodarka-wodno-sciekowa"))
    assert "call_code" not in found and "selection_mode" not in found and "opens_at" not in found
    assert found["who_may_apply"].startswith("Jednostki samorządu terytorialnego i ich związki;\nPodmioty świadczące")
    assert found["what_for"].startswith("budowa lokalnych oczyszczalni ścieków")
    assert found["budget"] == "Budżet naboru na realizację celu programu wynosi do 500 mln zł."
    assert found["budget_pln"] == "500000000"
    # The page states no funding level
    assert "funding_level" not in found


def test_who_may_apply_for_companies_is_the_whole_section() -> None:
    found = facts(read("przemysl-energochlonny"))
    assert found["who_may_apply"].startswith("Przedsiębiorcy w rozumieniu ustawy z dnia 6 marca 2018 r. Prawo")
    assert found["who_may_apply"].endswith("nie jest prowadzone postępowanie upadłościowe.")
    # "tys. zł" multiplies
    assert found["budget_pln"] == "348538790.00"


def test_a_funding_level_with_two_percentages_gives_none() -> None:
    found = facts(read("przestrzen-dla-przyrody-1"))
    assert found["funding_level"].startswith("W przypadku działań FEPW.02.03 i FENX.01.05 poziom dofinansowania do 15%")
    assert "max_funding_pct" not in found


def test_materials_keep_their_title_and_format_under_one_section() -> None:
    documents = read("przemysl-energochlonny")["documents"]

    assert [(d["title"], d["file_type"]) for d in documents] == [
        ("1 Ogłoszenie o III naborze - Przemysł energochłonny OZE", "pdf"),
        ("2 Regulamin trzeciego naboru Przemysł Energochłonny - OZE", "pdf"),
        ("3 Lista wymaganych załacznikow - Przemysł energochłonny OZE", "pdf"),
        ("4 Program Priorytetowy Przemysł Energochłonny - OZE", "pdf"),
        ("5 Załącznik 1 - Wytyczne Ekoinnowacyjność", "pdf"),
        ("6 Wzór wniosku o dofinansowanie", "pdf"),
    ]
    assert {d["section"] for d in documents} == {"materials"}
    assert all(d["url"].startswith("https://www.gov.pl/") and d["current"] for d in documents)


def test_an_archive_keeps_its_format_for_the_choice_to_leave_out() -> None:
    [document] = read("fenx0204-renaturyzacja")["documents"]
    assert (document["title"], document["file_type"]) == ("FENX 02 04 4 RENATURYZACJA NK", "7z")


def test_a_news_item_gives_no_facts_but_keeps_its_text() -> None:
    record = read("aktualnosc-ciezarowki")
    assert record["site"] == "govpl"
    assert record["facts"] == [] and record["documents"] == []
    assert record["text"]
