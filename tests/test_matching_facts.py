"""Facts derived in silver for the backend's company-to-call matching (migration 010)."""

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Connection, text


@pytest.fixture
def call(conn: Connection) -> Callable[..., str]:
    file_id = conn.execute(
        text("INSERT INTO ops.files (source, bucket, path, generation) VALUES ('t', 't', :p, '1') RETURNING id"),
        {"p": str(uuid.uuid4())},
    ).scalar_one()

    def _call(
        title: str = "Call",
        program: str | None = None,
        region: str | None = None,
        audience: list[str] | None = None,
        description: str | None = None,
        for_sme: bool | None = None,
        source: str = "xlsx",
    ) -> str:
        number = f"{source}:{uuid.uuid4()}"
        conn.execute(
            text(
                "INSERT INTO silver.call (call_number, source, url, title, program, region, audience, description, "
                "for_sme, for_sme_origin, last_run_id, last_seen_at, _file_id, _row_hash) "
                "VALUES (:n, :s, :u, :t, :p, :r, CAST(:a AS text[]), :d, :sme, :origin, 'r', now(), :f, 'h')"
            ),
            {
                "n": number,
                "s": source,
                "u": f"https://example.test/{uuid.uuid4()}",
                "t": title,
                "p": program,
                "r": region,
                "a": audience,
                "d": description,
                "sme": for_sme,
                "origin": None if for_sme is None else "column",
                "f": file_id,
            },
        )
        return number

    return _call


def regions(conn: Connection, number: str) -> set[str]:
    rows = conn.execute(text("SELECT region_code FROM silver.call_region WHERE call_number = :n"), {"n": number})
    return set(rows.scalars())


def themes(conn: Connection, number: str) -> set[str]:
    rows = conn.execute(text("SELECT theme_code FROM silver.call_theme WHERE call_number = :n"), {"n": number})
    return set(rows.scalars())


def criteria(conn: Connection, number: str, code: str) -> set[tuple[str, str, str]]:
    rows = conn.execute(
        text("SELECT value_text, strictness, value_origin FROM silver.criterion WHERE call_number = :n AND code = :c"),
        {"n": number, "c": code},
    )
    return {tuple(row) for row in rows}


class TestRegion:
    def test_the_region_column_wins(self, conn: Connection, call) -> None:
        number = call(region="Mazowieckie", program="FENG")
        assert regions(conn, number) == {"mazowieckie"}
        assert criteria(conn, number, "REGION") == {("mazowieckie", "hard", "region")}

    @pytest.mark.parametrize(
        ("program", "expected"),
        [
            ("FEMA", {"mazowieckie"}),
            ("FEMA.01.01", {"mazowieckie"}),
            ("FENG", {"country"}),
            ("1.priorytet FENG Wsparcie dla przedsiębiorców", {"country"}),
            ("FEnIKS", {"country"}),
            ("KPO", {"country"}),
            ("FEPW", {"lubelskie", "podkarpackie", "podlaskie", "świętokrzyskie", "warmińsko-mazurskie", "mazowieckie"}),
            ("Fundusze Europejskie dla Kujaw i Pomorza", {"kujawsko-pomorskie"}),
            ("Fundusze Europejskie dla Pomorza Zachodniego", {"zachodniopomorskie"}),
            ("Fundusze Europejskie dla Dolnego Śląska", {"dolnośląskie"}),
            ("Fundusze Europejskie dla Śląskiego", {"śląskie"}),
            ("Interreg Polska-Saksonia", set()),
        ],
    )
    def test_programme_gives_the_region_when_the_column_is_empty(
        self, conn: Connection, call, program: str, expected: set[str]
    ) -> None:
        number = call(program=program)
        assert regions(conn, number) == expected
        assert {value for value, *_ in criteria(conn, number, "REGION")} == expected

    def test_sheet_name_and_title_suffix_are_read_too(self, conn: Connection, call) -> None:
        sheet = call(region="Warmia i Mazury", program="Programy regionalne")
        titled = call(program="RP", title="8.5 Usługi społeczne, Fundusze Europejskie dla Lubelskiego")
        assert regions(conn, sheet) == {"warmińsko-mazurskie"}
        assert regions(conn, titled) == {"lubelskie"}
        assert criteria(conn, titled, "REGION") == {("lubelskie", "hard", "program")}

    def test_contract_constants_reach_the_region(self, conn: Connection, call) -> None:
        assert regions(conn, call(region="eu", source="sedia")) == {"eu"}
        assert regions(conn, call(region="Polska", source="govpl")) == {"country"}


class TestThemes:
    @pytest.mark.parametrize(
        ("title", "description", "expected"),
        [
            ("Cyfryzacja MŚP", None, {"DIGITALISATION"}),
            ("Ścieżka SMART", "Projekty B+R przedsiębiorstw", {"R_AND_D"}),
            ("Moje Ciepło", "Pompy ciepła w nowych budynkach", {"ENERGY_EFFICIENCY", "RENEWABLES"}),
            ("Go to Brand", "Udział w targach i internacjonalizacja", {"EXPORT"}),
            ("Wsparcie usług rozwojowych", "Szkolenia w BUR", {"TRAINING"}),
            ("Zakup maszyn", None, {"INVESTMENT"}),
            ("Platformy startowe", "Inkubacja start-upów", {"STARTUP"}),
            ("Ochrona bioróżnorodności", None, set()),
        ],
    )
    def test_keywords(self, conn: Connection, call, title: str, description: str | None, expected: set[str]) -> None:
        assert themes(conn, call(title=title, description=description)) == expected

    def test_feng_priority_one_is_research(self, conn: Connection, call) -> None:
        assert "R_AND_D" in themes(conn, call(title="Nabór dla pojedynczych firm", program="1.priorytet FENG Wsparcie"))

    def test_update_replaces_heuristic_themes(self, conn: Connection, call) -> None:
        number = call(title="Cyfryzacja")
        conn.execute(text("UPDATE silver.call SET title = 'Zakup maszyn' WHERE call_number = :n"), {"n": number})
        assert themes(conn, number) == {"INVESTMENT"}


class TestGroups:
    def test_applicant_kinds_become_soft_group_criteria(self, conn: Connection, call) -> None:
        number = call(audience=["Konsorcja przedsiębiorstw", "jednostki naukowe"])
        assert criteria(conn, number, "GROUP") == {
            ("consortium", "soft", "audience"),
            ("research_body", "soft", "audience"),
        }

    def test_sizes_are_not_groups(self, conn: Connection, call) -> None:
        number = call(audience=["mikro", "małe i średnie przedsiębiorstwa"])
        assert criteria(conn, number, "GROUP") == set()
        assert {value for value, *_ in criteria(conn, number, "SIZE")} == {"micro", "small", "medium"}


def test_mart_offer_exposes_the_facts(conn: Connection, call) -> None:
    number = call(
        title="Cyfryzacja dla konsorcjów",
        program="FEMA",
        audience=["Konsorcja przedsiębiorstw"],
        description="Opis naboru",
    )
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
    row = conn.execute(
        text(
            "SELECT m.regions, m.themes, m.groups, m.description FROM gold.mart_offer m "
            "JOIN silver.call c ON c.offer_id = m.offer_id WHERE c.call_number = :n"
        ),
        {"n": number},
    ).one()
    assert (row.regions, row.themes, row.groups, row.description) == (
        ["mazowieckie"],
        ["DIGITALISATION"],
        ["consortium"],
        "Opis naboru",
    )
