"""The reader of funduszeunijne.gov.pl call pages (app/core/parsers/sites/funduszeunijne.py).

The pages in tests/fixtures/pages/funduszeunijne/ were saved from the site in December 2026, whole:
* 214-innolab: under this address the portal shows 2.14 HORIZON BRIDGE, for small and medium companies;
* smart-konsorcja: FENG 1.1, companies of every size in consortia; documents only on the NCBR page;
* gospodarka-wodno-sciekowa-bof: Podlaskie 14.2, only the municipalities of one functional area; one outdated rule book;
* ochrona-ludnosci-fepz: Pomorze Zachodnie 13.2, local authorities; competitive;
* pomoc-techniczna-fer: technical assistance of the fisheries programme; its budget is in euro;
* technologie-strategiczne-dolny-slask: Dolny Śląsk 14.1, companies; two amounts in its budget section.
"""

from typing import Any

import pytest
from conftest import fixture_bytes

from app.core.contracts import Contract
from app.core.parsers import parse_records
from app.core.registry import CONTRACTS

SITE = "https://www.funduszeunijne.gov.pl/nabory/"


def read(name: str, url: str | None = None) -> dict[str, Any]:
    [record] = parse_records(
        CONTRACTS["call_page"], fixture_bytes(f"pages/funduszeunijne/{name}.html"), url or SITE + name
    )
    return record


def facts(record: dict[str, Any]) -> dict[str, str]:
    return {fact["field"]: fact["value"] for fact in record["facts"] if fact["ordinal"] == 1}


def test_a_page_on_the_site_gets_its_reader_and_the_same_text() -> None:
    on_site = read("smart-konsorcja")
    elsewhere = read("smart-konsorcja", url="https://example.test/nabor")

    assert on_site["site"] == "funduszeunijne"
    assert "site" not in elsewhere and "facts" not in elsewhere
    # The reader leaves the page as it found it: the text the model reads, and its hash, do not change
    assert (on_site["title"], on_site["text"]) == (elsewhere["title"], elsewhere["text"])


def test_the_header_gives_the_number_the_status_and_the_window() -> None:
    found = facts(read("smart-konsorcja"))
    assert found["call_code"] == "FENG.01.01-IP.01-004/26"
    assert found["status"] == "AKTUALNY"
    assert (found["opens_at"], found["closes_at"]) == ("2026-12-02", "2027-01-29")


def test_a_page_without_a_full_call_number_gives_none() -> None:
    assert "call_code" not in facts(read("214-innolab"))


def test_who_may_apply_is_the_text_of_its_section() -> None:
    assert facts(read("214-innolab"))["who_may_apply"] == (
        "Mikroprzedsiębiorstwa, małe i średnie przedsiębiorstwa (MŚP), prowadzące działalność gospodarczą na "
        "terytorium Rzeczypospolitej Polskiej"
    )
    assert facts(read("ochrona-ludnosci-fepz"))["who_may_apply"] == (
        "Wnioski o dofinansowanie mogą składać jednostki samorządu terytorialnego."
    )


@pytest.mark.parametrize(
    ("page", "budget", "pln"),
    [
        ("214-innolab", "5 mln zł", "5000000"),
        ("smart-konsorcja", "350 mln PLN", "350000000"),
        ("gospodarka-wodno-sciekowa-bof", "877 661,55 zł", "877661.55"),
        ("ochrona-ludnosci-fepz", "31 392 000,00 zł", "31392000.00"),
        # Euro is no złoty
        ("pomoc-techniczna-fer", "43 918 960,00 euro", None),
    ],
)
def test_the_budget_is_a_number_only_when_it_is_one_amount_in_zloty(page: str, budget: str, pln: str | None) -> None:
    found = facts(read(page))
    assert found["budget"] == budget
    assert found.get("budget_pln") == pln


def test_a_budget_with_two_amounts_stays_text() -> None:
    found = facts(read("technologie-strategiczne-dolny-slask"))
    assert "30 000 000,00 PLN, w tym na procedurę odwoławczą" in found["budget"]
    assert "budget_pln" not in found


def test_the_funding_level_gives_its_only_percentage() -> None:
    assert facts(read("gospodarka-wodno-sciekowa-bof"))["max_funding_pct"] == "95"
    # An amount in złoty next to the percentage is no second percentage
    assert facts(read("ochrona-ludnosci-fepz"))["max_funding_pct"] == "95"
    assert "max_funding_pct" not in facts(read("smart-konsorcja"))


def test_the_selection_mode_only_when_the_page_says_one_way() -> None:
    assert facts(read("ochrona-ludnosci-fepz"))["selection_mode"] == "competitive"
    assert "selection_mode" not in facts(read("214-innolab"))


def test_documents_keep_their_section_and_what_the_page_marks_outdated() -> None:
    documents = [d for d in read("gospodarka-wodno-sciekowa-bof")["documents"] if d["section"] == "regulation"]

    assert [(d["url"].rsplit("/", 1)[-1], d["file_type"], d["current"]) for d in documents] == [
        ("Regulamin_wyboru_projektow_14_2_Godpodarka_wodno_sciekowa_10_12_2026.pdf", "pdf", True),
        ("Komunikat_zmiana_Regulaminu_wyboru_projektow_10_12_2026.pdf", "pdf", True),
        # Listed under "Nieaktualne:"
        ("Regulamin_wyboru_projektow_14.pdf", "pdf", False),
    ]
    # The site links its own files relatively
    assert documents[0]["url"].startswith("https://www.funduszeunijne.gov.pl/media/")


def test_a_link_repeated_in_one_section_is_one_document_and_one_in_each_section() -> None:
    documents = read("smart-konsorcja")["documents"]
    assert [d["section"] for d in documents] == ["criteria", "regulation", "application_form", "agreement", "links"]
    assert {d["url"] for d in documents} == {
        "https://www.gov.pl/web/ncbr/feng0101-ip01-00426-sciezka-smart-projekty-realizowane-w-konsorcjach"
    }
    assert {d["file_type"] for d in documents} == {None}


def test_spaces_in_a_link_are_encoded() -> None:
    urls = [d["url"] for d in read("technologie-strategiczne-dolny-slask")["documents"]]
    assert all(" " not in url for url in urls)
    assert any("zal.%20do%20Uchwaly%20KM%20208" in url for url in urls)


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        # Verbatim from the page of FEDS.09.07-IP.03-558/26 (December 2026): the institution pasted an address after junk
        (
            "/umbraco/plugins/:https:/funduszeuedolnoslaskie.pl/sites/default/files/2026/11/15063/zal.%20do.pdf",
            "https://funduszeuedolnoslaskie.pl/sites/default/files/2026/11/15063/zal.%20do.pdf",
        ),
        (
            "2027:https://funduszeuedolnoslaskie.pl/sites/default/files/2026/01/12613/kryteria.pdf",
            "https://funduszeuedolnoslaskie.pl/sites/default/files/2026/01/12613/kryteria.pdf",
        ),
        # A redirect's parameter is not a pasted address
        ("/redirect?url=https://example.test/a.pdf", "https://www.funduszeunijne.gov.pl/redirect?url=https://example.test/a.pdf"),
        ("/media/1/Regulamin.pdf", "https://www.funduszeunijne.gov.pl/media/1/Regulamin.pdf"),
    ],
)
def test_a_pasted_address_is_the_link(href: str, expected: str) -> None:
    from app.core.parsers.sites.funduszeunijne import _absolute

    assert _absolute(href, SITE + "nr-feds0907") == expected


def test_a_page_in_another_template_gives_no_facts_but_keeps_its_text() -> None:
    [record] = parse_records(CONTRACTS["call_page"], fixture_bytes("call_page.html"), SITE + "inny-szablon")
    assert record["site"] == "funduszeunijne"
    assert record["facts"] == [] and record["documents"] == []
    assert record["text"].startswith("Bony na cyfryzację")


def _page_contract(sites: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "source": "x",
        "format": "html",
        "raw_table": "bronze.x",
        "raw_mode": "jsonb",
        "passthrough": True,
        "parser": {"page": {"sites": sites}},
    }


def test_a_contract_naming_an_unknown_reader_is_refused() -> None:
    with pytest.raises(ValueError, match="no site reader called 'nowhere'"):
        Contract.model_validate(_page_contract([{"parser": "nowhere", "hosts": ["example.test"]}]))


def test_hosts_are_bare_lower_case_names() -> None:
    with pytest.raises(ValueError, match="lower-case host names"):
        Contract.model_validate(_page_contract([{"parser": "funduszeunijne", "hosts": ["https://Example.test/"]}]))
