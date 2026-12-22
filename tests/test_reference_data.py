"""Reference data (migration 023): the TERC register as a source, the regional aid map, areas and the places calls
name. The TERC file is the real one of GUS (stan na 2026-01-01). One transaction per test, rolled back."""

from datetime import date

import pytest
from sqlalchemy import Connection, text

from app.api.dictionaries import cost_types, get_teryt, search_teryt, specialisations
from app.core.contracts import load_contracts
from app.core.processing import RejectedFile
from tests.conftest import fixture_bytes
from tests.test_extract_calls import apply, mart_offer, offer  # noqa: F401  (offer is a fixture)

CONTRACT = load_contracts()["teryt"]
TERC = fixture_bytes("teryt/TERC_Urzedowy_2026-01-01.csv")
# Later than any load in the dev database: a snapshot older than the one there would be skipped as stale
LATER = "2099-01-01T00:00:00+00:00"


@pytest.fixture
def terc(conn: Connection, land) -> None:
    land(CONTRACT, TERC, landed_at=LATER)


def without(content: bytes, *codes: str) -> bytes:
    """The register less some units (WOJ;POW;GMI;RODZ at the start of each line)."""
    lines = content.decode("utf-8-sig").splitlines()
    keep = [line for line in lines if "".join(line.split(";")[:4]) not in codes]
    assert len(keep) == len(lines) - len(codes)
    return ("﻿" + "\r\n".join(keep) + "\r\n").encode("utf-8")


def unit(conn: Connection, code: str):
    return conn.execute(text("SELECT * FROM silver.v_teryt_unit WHERE code = :c"), {"c": code}).mappings().one_or_none()


class TestRegister:
    def test_the_real_file_gives_every_level(self, conn: Connection, terc) -> None:
        levels = dict(conn.execute(text("SELECT level, count(*) FROM silver.v_teryt_unit GROUP BY 1")).all())
        assert levels == {"voivodeship": 16, "county": 380, "municipality": 2479, "part": 1485}

    def test_codes_and_names_are_the_registers(self, conn: Connection, terc) -> None:
        assert dict(unit(conn, "02")) == {
            "code": "02", "name": "DOLNOŚLĄSKIE", "kind_name": "województwo", "level": "voivodeship",
            "gmina": None, "voivodeship": "dolnośląskie", "county": None, "valid_on": date(2026, 1, 1),
        }
        assert (unit(conn, "0201")["name"], unit(conn, "0201")["level"]) == ("bolesławiecki", "county")
        town = unit(conn, "0201011")
        assert (town["name"], town["kind_name"], town["gmina"], town["county"]) == (
            "Bolesławiec", "gmina miejska", "020101", "bolesławiecki"
        )
        assert unit(conn, "0201044")["level"] == "part"  # the town of the urban-rural gmina Nowogrodziec

    def test_the_voivodeships_the_loader_knows_have_their_codes(self, conn: Connection, terc) -> None:
        mismatched = conn.execute(
            text(
                "SELECT r.code FROM silver.region r LEFT JOIN silver.v_teryt_unit t ON t.code = r.teryt "
                "WHERE r.level = 'voivodeship' AND t.voivodeship IS DISTINCT FROM r.code"
            )
        ).scalars().all()
        assert mismatched == []

    def test_a_unit_missing_from_the_next_file_is_no_longer_in_force(self, conn: Connection, land, terc) -> None:
        land(CONTRACT, without(TERC, "0201044", "0201045"), landed_at="2099-02-01T00:00:00+00:00")
        assert unit(conn, "0201044") is None
        assert unit(conn, "0201043") is not None

    def test_a_cut_file_does_not_retire_the_register(self, conn: Connection, land, terc) -> None:
        cut = b"\n".join(TERC.splitlines()[:3000]) + b"\n"
        with pytest.raises(RejectedFile, match="max_drop_ratio"):
            land(CONTRACT, cut, landed_at="2099-02-01T00:00:00+00:00")


class TestAidMap:
    """Dz.U. 2026 poz. 1117, annex: the maximum intensity for a large enterprise, then the SME increase (§ 4)."""

    @pytest.mark.parametrize(
        ("place", "code", "day", "large"),
        [
            ("Lublin", "0663011", "2026-06-01", 50),
            ("Kraków", "1261011", "2026-06-01", 40),
            ("Oświęcim, podregion oświęcimski", "1213011", "2023-01-01", 40),
            ("Oświęcim, podregion oświęcimski", "1213011", "2023-02-16", 50),
            ("Bełchatów, gmina listed in row I.15", "1001022", "2026-06-01", 50),
            ("Łódź, rest of Łódzkie", "1061011", "2026-06-01", 40),
            ("Siedlce, podregion siedlecki", "1464011", "2026-06-01", 50),
            ("Radom, rest of Mazowiecki regionalny", "1463011", "2026-06-01", 40),
            ("Katowice, podregion katowicki", "2469011", "2026-06-01", 40),
            ("Częstochowa, rest of Śląskie", "2464011", "2026-06-01", 30),
            ("Poznań", "3064011", "2024-12-31", 20),
            ("Poznań", "3064011", "2025-01-01", 15),
            ("Wałbrzych", "0265011", "2026-06-01", 25),
            ("Tłuszcz, gmina listed in row II.3", "1434113", "2026-06-01", 35),
            ("Grodzisk Mazowiecki, row II.4", "1405043", "2026-06-01", 25),
        ],
    )
    def test_the_annex(self, conn: Connection, place: str, code: str, day: str, large: int) -> None:
        found = conn.execute(text("SELECT silver.aid_intensity(:c, CAST(:d AS date))"), {"c": code, "d": day})
        assert found.scalar_one() == large, place

    @pytest.mark.parametrize(("place", "code"), [("Warszawa", "1465011"), ("Piaseczno", "1418043")])
    def test_no_regional_aid_in_the_rest_of_the_capital_region(self, conn: Connection, place: str, code: str) -> None:
        assert conn.execute(text("SELECT silver.aid_intensity(:c, DATE '2026-06-01')"), {"c": code}).scalar_one() is None

    def test_smaller_firms_get_more(self, conn: Connection) -> None:
        values = conn.execute(
            text(
                "SELECT silver.aid_intensity('1261011', s, DATE '2026-06-01') "
                "FROM unnest(ARRAY['micro', 'small', 'medium', 'large']) s"
            )
        ).scalars().all()
        assert values == [60, 60, 50, 40]

    def test_only_a_gmina_has_an_intensity(self, conn: Connection) -> None:
        assert conn.execute(text("SELECT silver.aid_intensity('1001', DATE '2026-06-01')")).scalar_one() is None

    def test_every_county_is_in_one_subregion_and_region(self, conn: Connection) -> None:
        counts = conn.execute(
            text(
                "SELECT count(*), count(DISTINCT left(nuts3, 4)), count(DISTINCT nuts3) FROM silver.nuts_county"
            )
        ).one()
        assert tuple(counts) == (380, 17, 73)


class TestAreas:
    def test_eastern_poland_is_the_programmes_area(self, conn: Connection) -> None:
        inside = conn.execute(
            text(
                "SELECT code, silver.in_area('EASTERN_POLAND', code) FROM unnest(ARRAY["
                "'0663011', '1863011', '2061011', '2661011', '2862011', '1463011', '1465011', '1418043', '1261011'"
                "]) code"
            )
        ).all()
        assert dict(inside) == {
            "0663011": True, "1863011": True, "2061011": True, "2661011": True, "2862011": True,  # five voivodeships
            "1463011": True,  # Radom: Mazowiecki regionalny
            "1465011": False, "1418043": False,  # Warsaw and Piaseczno: Warszawski stołeczny
            "1261011": False,
        }

    def resolved(self, conn: Connection, number: str) -> dict:
        rows = conn.execute(
            text("SELECT name, units, candidates FROM silver.v_call_area_unit WHERE call_number = :n"), {"n": number}
        ).all()
        return {row.name: (row.units, row.candidates) for row in rows}

    def test_names_a_call_gives_resolve_to_units(self, conn: Connection, terc, offer) -> None:
        number = offer()
        apply(
            conn,
            number,
            regions={"values": ["łódzkie"], "confidence": "llm", "evidence": "x"},
            areas={
                "areas": [
                    {"name": "powiat bełchatowski", "kind": "county"},
                    {"name": "Kleszczów", "kind": "municipality"},
                    {"name": "miasto Bełchatów", "kind": "municipality"},
                    {"name": "Bełchatów", "kind": "municipality"},
                    {"name": "podregion piotrkowski", "kind": "subregion"},
                    {"name": "obszar FST", "kind": "fst"},
                    {"name": "powiat nieistniejący", "kind": "county"},
                ],
                "confidence": "llm",
                "evidence": "x",
            },
        )

        found = self.resolved(conn, number)

        assert found["powiat bełchatowski"] == (["1001"], 1)
        assert found["Kleszczów"] == (["100104"], 1)
        assert found["miasto Bełchatów"] == (["100101"], 1)
        assert found["Bełchatów"] == (None, 2)  # the town and the rural gmina: ambiguous
        units, candidates = found["podregion piotrkowski"]
        assert candidates == 1 and "1001" in units and "1062" in units
        assert found["obszar FST"] == (None, 0)
        assert found["powiat nieistniejący"] == (None, 0)
        reasons = dict(
            conn.execute(
                text("SELECT name, reason FROM ops.v_unresolved_areas WHERE call_number = :n"), {"n": number}
            ).all()
        )
        assert reasons == {"Bełchatów": "ambiguous", "obszar FST": "no register", "powiat nieistniejący": "no match"}

    def test_the_calls_voivodeship_decides_between_namesakes(self, conn: Connection, terc, offer) -> None:
        # Powiat bielski is in śląskie and in podlaskie
        anywhere, in_silesia = offer(), offer()
        bielski = {"areas": [{"name": "powiat bielski", "kind": "county"}], "confidence": "llm", "evidence": "x"}
        apply(conn, anywhere, areas=bielski)
        apply(conn, in_silesia, areas=bielski, regions={"values": ["śląskie"], "confidence": "llm", "evidence": "x"})

        assert self.resolved(conn, anywhere)["powiat bielski"] == (None, 2)
        assert self.resolved(conn, in_silesia)["powiat bielski"] == (["2402"], 1)

    def test_the_offer_carries_the_units(self, conn: Connection, terc, offer) -> None:
        number = offer()
        apply(conn, number, areas={"areas": [{"name": "Polska Wschodnia", "kind": "eastern_poland"},
                                             {"name": "obszar FST", "kind": "fst"}],
                                   "confidence": "llm", "evidence": "x"})
        areas = {area["name"]: area for area in mart_offer(conn, number)["areas"]}
        assert areas["obszar FST"]["units"] is None
        assert {"06", "18", "20", "26", "28", "1463"} <= set(areas["Polska Wschodnia"]["units"])


class TestApi:
    def test_a_place_picker(self, conn: Connection, terc) -> None:
        found = search_teryt(conn, q="kleszcz", level=["municipality"], voivodeship=None, limit=10)
        assert [(u["name"], u["voivodeship"]) for u in found] == [
            ("Kleszczele", "podlaskie"), ("Kleszczewo", "wielkopolskie"), ("Kleszczów", "łódzkie")
        ]
        [exact] = search_teryt(conn, q="kleszczów", level=None, voivodeship="Łódzkie", limit=10)
        assert (exact["code"], exact["county"]) == ("1001042", "bełchatowski")
        assert search_teryt(conn, q="100%", level=None, voivodeship=None, limit=10) == []

    def test_the_picker_forgives_how_people_type(self, conn: Connection, terc) -> None:
        def names(q: str) -> list[str]:
            return [u["name"] for u in search_teryt(conn, q=q, level=["municipality"], voivodeship=None, limit=10)]

        # No diacritics, a leading "gmina", upper case: all find the same unit as the exact spelling
        assert names("kleszczow") == names("Kleszczów") == names("Gmina Kleszczów") == names("KLESZCZÓW")
        assert names("kleszczow") == ["Kleszczów"]
        assert names("gmina") == []  # the bare word is matched as a name prefix, not stripped as a kind

    def test_a_gmina_with_its_regions_and_aid(self, conn: Connection, terc) -> None:
        detail = get_teryt("1001042", conn, on=date(2026, 6, 1))
        assert (detail["nuts3"], detail["nuts2"]) == ("PL713", "PL71")
        assert detail["areas"] == ["PL71", "PL713"]
        assert detail["aid"] == {"on": date(2026, 6, 1), "micro": 70.0, "small": 70.0, "medium": 60.0, "large": 50.0}

    def test_a_county_has_no_aid_of_its_own(self, conn: Connection, terc) -> None:
        assert get_teryt("1001", conn, on=None)["aid"] is None

    def test_dictionaries(self, conn: Connection) -> None:
        kis = specialisations(conn)
        assert [k["code"] for k in kis][:2] == ["KIS1", "KIS2"] and len(kis) == 13
        assert len(cost_types(conn)) == 12
