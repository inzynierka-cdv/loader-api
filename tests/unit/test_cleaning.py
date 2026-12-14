from decimal import Decimal

import pytest

from app.core.cleaning import (
    CleanError,
    apply_steps,
    bool_pl,
    call_code,
    cpv_codes,
    date_value,
    derive_value,
    first_text,
    integer,
    is_period,
    json_path,
    millions,
    nip,
    null_if,
    number,
    pl_range,
    regex_replace,
    strip_html,
    text,
    title_case,
    url,
    validate_steps,
)


class TestText:
    def test_collapses_whitespace_and_non_breaking_spaces(self) -> None:
        assert text("  Ala\u00a0 ma\u200b   kota\t") == "Ala ma kota"

    @pytest.mark.parametrize("placeholder", ["", "  ", "-", "N/A", "brak", "Brak danych", "null"])
    def test_placeholders_become_none(self, placeholder: str) -> None:
        assert text(placeholder) is None

    def test_none_stays_none(self) -> None:
        assert text(None) is None

    def test_numbers_are_turned_into_text(self) -> None:
        assert text(12) == "12"

    def test_boolean_is_refused(self) -> None:
        with pytest.raises(CleanError):
            text(True)

    def test_normalises_unicode_to_nfc(self) -> None:
        assert text("Ło\u0301dz\u0301") == "Łódź"


class TestNumber:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("1 234,50 zł", "1234.50"),
            ("1\u00a0234,50", "1234.50"),
            ("1,234.5", "1234.5"),
            ("1.234.567", "1234567"),
            ("1,234,567", "1234567"),
            ("15 mln", "15000000"),
            ("2,5 mld zł", "2500000000"),
            ("72392000", "72392000"),
            (28.46, "28.46"),
            (-3, "-3"),
        ],
    )
    def test_formats(self, raw, expected: str) -> None:
        assert number(raw) == Decimal(expected)

    def test_forced_decimal_separator(self) -> None:
        assert number("1.234", decimal=",") == Decimal("1234")
        assert number("1.234", decimal=".") == Decimal("1.234")

    @pytest.mark.parametrize("raw", ["abc", "zł", True])
    def test_garbage_raises(self, raw) -> None:
        with pytest.raises(CleanError):
            number(raw)

    def test_empty_is_none(self) -> None:
        assert number("n/a") is None

    def test_millions_in_millions(self) -> None:
        assert millions("28,5") == Decimal("28500000")

    def test_millions_already_in_units(self) -> None:
        assert millions(72392000) == Decimal("72392000")

    def test_integer(self) -> None:
        assert integer("12") == 12
        with pytest.raises(CleanError):
            integer("1,5")


class TestIdentifiers:
    def test_nip_with_prefix_and_dashes(self) -> None:
        assert nip("PL 526-025-02-74") == "5260250274"

    @pytest.mark.parametrize("raw", ["5260250275", "123", "abcdefghij"])
    def test_invalid_nip(self, raw: str) -> None:
        with pytest.raises(CleanError):
            nip(raw)

    def test_cpv_codes_keep_order_and_drop_repeats(self) -> None:
        assert cpv_codes("15810000-9 (Pieczywo),15811100-7 (Chleb), 15810000-9") == ["15810000-9", "15811100-7"]

    def test_cpv_codes_without_a_code(self) -> None:
        assert cpv_codes("pieczywo") is None

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Nabór nr FEPD.02.12-IZ.00-001/26 dla JST", "FEPD.02.12-IZ.00-001/26"),
            ("Ogłoszenie o naborze FENX.02.04-IW.01-005/26", "FENX.02.04-IW.01-005/26"),
            ("https://www.funduszeunijne.gov.pl/nabory/feng0101-ip01-00426", "FENG.01.01-IP.01-004/26"),
            ("https://www.gov.pl/web/nfosigw/fenx0204-iw01-00326---tryb", "FENX.02.04-IW.01-003/26"),
            ("https://rpo.example.pl/nabor-fepk-08-01-iz-00-001-24", "FEPK.08.01-IZ.00-001/24"),
            ("https://lubelskie.example/felu.08.05-iz.00-003-26", "FELU.08.05-IZ.00-003/26"),
            ("https://fe.example/feds1801-ip01-50626-18", "FEDS.18.01-IP.01-506/26"),
            ("FEMA.07.02-IP.01-129/2026", "FEMA.07.02-IP.01-129/26"),
            ("KPOD.01.03-IW.01-001/24", "KPOD.01.03-IW.01-001/24"),
        ],
    )
    def test_call_code_in_titles_and_links(self, raw: str, expected: str) -> None:
        assert call_code(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            # A project's number (four digits) runs many calls: it must not merge them
            "FENG.02.24-IP.07-0001/23",
            "https://www.funduszeunijne.gov.pl/nabory/aktualne-nabory",
            "Działanie 1.1 Ścieżka SMART",
            "XFENG.01.01-IP.01-004/26",
            None,
        ],
    )
    def test_no_call_code(self, raw) -> None:
        assert call_code(raw) is None


class TestUrl:
    def test_drops_tracking_fragment_and_trailing_slash(self) -> None:
        assert url("https://Example.com/a/?utm_source=x&b=1#frag") == "https://example.com/a?b=1"

    def test_unwraps_outlook_safelinks(self) -> None:
        wrapped = "https://eur.safelinks.protection.outlook.com/?url=https%3A%2F%2Fexample.com%2Fx%2F&data=1"
        assert url(wrapped) == "https://example.com/x"

    def test_adds_scheme_to_www(self) -> None:
        assert url("www.Example.com/x/") == "https://www.example.com/x"

    @pytest.mark.parametrize("raw", ["mailto:a@b.pl", "not a url", "ftp://example.com/x"])
    def test_other_schemes_are_dropped(self, raw: str) -> None:
        assert url(raw) is None

    def test_query_order_does_not_matter(self) -> None:
        assert url("https://a.pl/x?b=2&a=1") == url("https://a.pl/x?a=1&b=2")


class TestDates:
    @pytest.mark.parametrize(
        ("raw", "edge", "expected"),
        [
            ("31.12.2026", "start", "2026-12-31T00:00:00+01:00"),
            ("31.12.2026", "end", "2026-12-31T23:59:59+01:00"),
            ("2026-06-15", "start", "2026-06-15T00:00:00+02:00"),
            ("9 XII 2026", "start", "2026-12-09T00:00:00+01:00"),
            ("9 grudnia 2026", "end", "2026-12-09T23:59:59+01:00"),
            ("2026-06-15T10:30:00Z", "start", "2026-06-15T10:30:00+00:00"),
            ("2026-06-15T10:30:00+02:00", "start", "2026-06-15T10:30:00+02:00"),
            # A spreadsheet date cell has no zone; at the end of a period it means the whole day
            ("2026-06-15T00:00:00", "end", "2026-06-15T23:59:59+02:00"),
            ("2019-03-08+01:00", "start", "2019-03-08T00:00:00+01:00"),
        ],
    )
    def test_formats(self, raw: str, edge: str, expected: str) -> None:
        assert date_value(raw, edge=edge).isoformat() == expected

    @pytest.mark.parametrize("raw", ["31.02.2026", "kiedyś", "12 2026", "32 XII 2026"])
    def test_impossible_dates_raise(self, raw: str) -> None:
        with pytest.raises(CleanError):
            date_value(raw)

    def test_as_date_reads_the_day_in_warsaw(self) -> None:
        assert date_value("2026-12-31T23:30:00Z", as_date=True).isoformat() == "2027-01-01"

    @pytest.mark.parametrize(
        ("raw", "period", "expected"),
        [
            ("IV kwartał 2026", "start", "2026-10-01T00:00:00+02:00"),
            ("IV\u00a0kwartał 2026", "end", "2026-12-31T23:59:59+01:00"),
            ("planowany nabór II kw. 2027", "start", "2027-04-01T00:00:00+02:00"),
            ("październik 2026", "start", "2026-10-01T00:00:00+02:00"),
            ("kwiecień 2027", "end", "2027-04-30T23:59:59+02:00"),
            ("luty 2028", "end", "2028-02-29T23:59:59+01:00"),
            ("grudnia 2026", "end", "2026-12-31T23:59:59+01:00"),
        ],
    )
    def test_periods(self, raw: str, period: str, expected: str) -> None:
        assert date_value(raw, period=period).isoformat() == expected

    def test_period_is_not_a_date_unless_allowed(self) -> None:
        with pytest.raises(CleanError):
            date_value("IV kwartał 2026")

    def test_two_quarters_are_ambiguous(self) -> None:
        with pytest.raises(CleanError):
            date_value("IV kwartał 2026/I kwartał 2027", period="start")

    def test_is_period(self) -> None:
        assert is_period("IV kwartał 2026") is True
        assert is_period("październik 2026") is True
        assert is_period("31.12.2026") is False
        assert is_period(None) is None

    def test_range_parts(self) -> None:
        raw = "od 9 XII 2024 do 10 I 2025"
        assert pl_range(raw, "start").isoformat() == "2024-12-09T00:00:00+01:00"
        assert pl_range(raw, "end").isoformat() == "2025-01-10T23:59:59+01:00"

    def test_single_date_is_read_as_that_date(self) -> None:
        assert pl_range("15.01.2026", "end").isoformat() == "2026-01-15T23:59:59+01:00"

    def test_range_with_a_period_on_each_side(self) -> None:
        assert pl_range("od października 2026 do grudnia 2026", "end", period="end").isoformat() == (
            "2026-12-31T23:59:59+01:00"
        )


class TestTextHelpers:
    def test_first_text_prefers_language(self) -> None:
        value = {"pl": ["", "Tytuł"], "en": "Title"}
        assert first_text(value, prefer=["en"]) == "Title"
        assert first_text(value) == "Tytuł"

    def test_strip_html(self) -> None:
        assert strip_html("<p>Ala &amp; <b>kot</b></p>") == "Ala & kot"

    def test_title_case_for_voivodeships(self) -> None:
        assert title_case("KUJAWSKO-POMORSKIE") == "Kujawsko-Pomorskie"
        assert title_case("ŚLĄSKIE") == "Śląskie"

    def test_regex_replace_footnote_marker(self) -> None:
        assert regex_replace("Moje Ciepło*", r"\s*\*+$") == "Moje Ciepło"

    def test_null_if_value_and_prefix(self) -> None:
        assert null_if("Nie dotyczy", values=["nie dotyczy"]) is None
        assert null_if("Brak informacji o...", prefixes=["brak"]) is None
        assert null_if("Warszawa", values=["nie dotyczy"]) == "Warszawa"

    def test_json_path_in_text_and_object(self) -> None:
        assert json_path('{"a": {"b": [1, 2]}}', "$.a.b[0]") == 1
        assert json_path({"a": 5}, "$.a") == 5
        assert json_path({"a": 5}, "$.zzz") is None

    def test_json_path_on_invalid_json(self) -> None:
        with pytest.raises(CleanError):
            json_path("{nope", "$.a")

    def test_bool_pl(self) -> None:
        assert bool_pl("Tak") is True
        assert bool_pl("nie") is False
        assert bool_pl(None) is None
        with pytest.raises(CleanError):
            bool_pl("może")


class TestSteps:
    def test_steps_run_in_order(self) -> None:
        assert apply_steps("  1 234,5 zł ", ["text", "number", {"multiply": {"by": 2}}]) == Decimal("2469.0")

    def test_none_flows_through(self) -> None:
        assert apply_steps(None, ["text", "url", {"date": {"edge": "end"}}]) is None

    def test_unknown_step_is_refused(self) -> None:
        with pytest.raises(ValueError, match="unknown cleaning step"):
            validate_steps("t", "c", ["telepathy"])

    def test_unknown_argument_is_refused(self) -> None:
        with pytest.raises(ValueError, match="no argument"):
            validate_steps("t", "c", [{"truncate": {"max_chars": 3, "bogus": 1}}])

    def test_missing_required_argument_is_refused(self) -> None:
        with pytest.raises(ValueError, match="needs argument"):
            validate_steps("t", "c", [{"truncate": {}}])

    def test_a_step_is_a_single_key(self) -> None:
        with pytest.raises(ValueError):
            validate_steps("t", "c", [{"truncate": {"max_chars": 3}, "text": {}}])


class TestDerive:
    def test_format(self) -> None:
        assert derive_value({"format": "xlsx:{a}:{b}"}, {"a": "1", "b": "x"}) == "xlsx:1:x"

    def test_format_with_empty_inputs_is_none(self) -> None:
        assert derive_value({"format": "xlsx:{a}:{b}"}, {"a": None, "b": ""}) is None

    def test_hash_ignores_case_and_is_stable(self) -> None:
        one = derive_value({"hash": ["a", "b"]}, {"a": "Ala", "b": "Kot"})
        assert one == derive_value({"hash": ["a", "b"]}, {"a": "ala", "b": "KOT"})
        assert len(one) == 16

    def test_hash_of_nothing_is_none(self) -> None:
        assert derive_value({"hash": ["a"]}, {"a": None}) is None

    def test_coalesce_and_case(self) -> None:
        assert derive_value({"coalesce": ["a", "b"]}, {"a": None, "b": 2}) == 2
        rule = {"case": [{"if_set": "a", "value": "x"}, {"if_set": "b", "value": "y"}]}
        assert derive_value(rule, {"a": None, "b": 1}) == "y"
        assert derive_value(rule, {"a": 1, "b": 1}) == "x"
        assert derive_value(rule, {"a": None, "b": None}) is None

    def test_only_if_empty_keeps_the_current_value(self) -> None:
        rule = {"if_set": "a", "value": True, "only_if_empty": True}
        assert derive_value(rule, {"a": 1}, current=False) is False
        assert derive_value(rule, {"a": 1}, current=None) is True

    def test_when_applies_the_rule_only_to_matching_rows(self) -> None:
        rule = {"coalesce": ["better", "url"], "when": {"kind": "cascade"}}
        assert derive_value(rule, {"kind": "cascade", "better": "b", "url": "u"}, current="u") == "b"
        assert derive_value(rule, {"kind": "cascade", "better": None, "url": "u"}, current="u") == "u"
        assert derive_value(rule, {"kind": "grant", "better": "b", "url": "u"}, current="u") == "u"

    def test_then_cleans_the_result(self) -> None:
        assert derive_value({"format": " {a} ", "then": ["upper"]}, {"a": "ala"}) == "ALA"
