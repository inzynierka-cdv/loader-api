"""Cleaning functions that contracts refer to by name.

A contract lists steps per column (`clean: {opens_at: [text, {date: {edge: start}}]}`); the steps run in order
and the output of one is the input of the next. A step never looks at which source the value came from:
anything specific to a source belongs in the contract as an argument.

`None` flows through every step untouched. A value that cannot be cleaned raises `CleanError`, and the row
builder decides what that means (the column becomes NULL, or the row is rejected when the column is required).
"""

import hashlib
import inspect
import json
import re
import unicodedata
from collections.abc import Callable
from calendar import monthrange
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from jsonpath_ng.ext import parse as parse_jsonpath

DEFAULT_TZ = "Europe/Warsaw"

SPACES = dict.fromkeys(map(ord, "\u00a0\u2007\u2009\u202f\u200b\u200c\u200d\ufeff\t\r\n\v\f"), " ")
PLACEHOLDERS = {"", "-", "–", "—", "n/d", "nd", "n/a", "na", "brak", "brak danych", "b.d.", "bd", "null", "none"}

ROMAN_MONTHS = {
    "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6,
    "VII": 7, "VIII": 8, "IX": 9, "X": 10, "XI": 11, "XII": 12,
}  # fmt: skip
# Month names in the genitive (`9 grudnia`) and the nominative (`grudzień 2026`)
POLISH_MONTHS = {
    "stycznia": 1, "lutego": 2, "marca": 3, "kwietnia": 4, "maja": 5, "czerwca": 6,
    "lipca": 7, "sierpnia": 8, "września": 9, "października": 10, "listopada": 11, "grudnia": 12,
    "styczeń": 1, "luty": 2, "marzec": 3, "kwiecień": 4, "maj": 5, "czerwiec": 6,
    "lipiec": 7, "sierpień": 8, "wrzesień": 9, "październik": 10, "listopad": 11, "grudzień": 12,
}  # fmt: skip
QUARTER_NUMBERS = {"I": 1, "II": 2, "III": 3, "IV": 4, "1": 1, "2": 2, "3": 3, "4": 4}
UNITS = {"tys": 1_000, "mln": 1_000_000, "mld": 1_000_000_000}

TRACKING_PARAMS = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "_hsenc", "_hsmi")


class CleanError(ValueError):
    """The value cannot be turned into what the step promises."""


def _squash(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(SPACES)
    return re.sub(r" {2,}", " ", text).strip()


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise CleanError(f"expected text, got a boolean: {value!r}")
    if isinstance(value, str):
        return _squash(value)
    if isinstance(value, int | float | Decimal):
        return str(value)
    raise CleanError(f"expected text, got {type(value).__name__}")


def text(value: Any) -> str | None:
    """Unicode NFC, no non-breaking or zero-width spaces, collapsed whitespace, placeholders become NULL."""
    result = _as_text(value)
    if result is None or result.casefold() in PLACEHOLDERS:
        return None
    return result


def lower(value: Any) -> str | None:
    result = text(value)
    return None if result is None else result.casefold()


def upper(value: Any) -> str | None:
    result = text(value)
    return None if result is None else result.upper()


def null_if(value: Any, values: list[str] | None = None, prefixes: list[str] | None = None) -> str | None:
    """NULL when the text equals one of `values` or starts with one of `prefixes` (case-insensitive)."""
    result = text(value)
    if result is None:
        return None
    folded = result.casefold()
    if folded in {item.casefold() for item in values or []}:
        return None
    if any(folded.startswith(prefix.casefold()) for prefix in prefixes or []):
        return None
    return result


def strip_html(value: Any) -> str | None:
    result = _as_text(value)
    if result is None:
        return None
    return text(BeautifulSoup(result, "lxml").get_text(" "))


def truncate(value: Any, max_chars: int) -> str | None:
    result = text(value)
    return None if result is None else result[:max_chars]


def regex_extract(value: Any, pattern: str, group: int = 1) -> str | None:
    result = text(value)
    if result is None:
        return None
    found = re.search(pattern, result)
    return found.group(group) if found else None


def regex_replace(value: Any, pattern: str, repl: str = "") -> str | None:
    result = text(value)
    return None if result is None else text(re.sub(pattern, repl, result))


def matches(value: Any, pattern: str, false_as_null: bool = False) -> bool | None:
    """True when the pattern is found. With `false_as_null` a miss is NULL, for guesses that can only confirm."""
    result = text(value)
    if result is None:
        return None
    found = re.search(pattern, result, re.IGNORECASE) is not None
    return found or (None if false_as_null else False)


def first_text(value: Any, prefer: list[str] | None = None) -> str | None:
    """First non-empty string out of a string, a list, or a {language: string | list} mapping."""
    if value is None or isinstance(value, str):
        return text(value)
    if isinstance(value, list | tuple):
        return next((found for item in value if (found := first_text(item, prefer))), None)
    if isinstance(value, dict):
        order = [key for key in prefer or [] if key in value] + [key for key in value if key not in (prefer or [])]
        return next((found for key in order if (found := first_text(value[key], prefer))), None)
    return text(value)


def default(value: Any, to: Any) -> Any:
    """`to` when the value is empty, for NOT NULL columns that have a sensible fallback."""
    return to if value is None else value


def first(value: Any) -> Any:
    if isinstance(value, list | tuple):
        return value[0] if value else None
    return value


def join(value: Any, sep: str = ", ") -> str | None:
    if value is None:
        return None
    if isinstance(value, list | tuple):
        return text(sep.join(part for item in value if (part := text(item))))
    return text(value)


def split(value: Any, sep: str = ",") -> list[str] | None:
    result = text(value)
    if result is None:
        return None
    return [part for item in result.split(sep) if (part := text(item))] or None


def json_path(value: Any, expr: str) -> Any:
    """First match of a JSONPath inside a value that is a JSON document or the text of one."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as error:
            raise CleanError(f"not JSON: {error}") from error
    found = parse_jsonpath(expr).find(value)
    return found[0].value if found else None


def number(value: Any, decimal: str | None = None) -> Decimal | None:
    """`1 234,50 zł`, `72392000`, `28.46`, `1,234.5` to Decimal. `decimal` forces the decimal separator."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise CleanError(f"expected a number, got a boolean: {value!r}")
    if isinstance(value, int | float | Decimal):
        return Decimal(str(value))
    cleaned = text(value)
    if cleaned is None:
        return None
    unit = re.search(r"\b(mld|mln|tys)\b", cleaned, re.IGNORECASE)
    scale = UNITS[unit.group(1).lower()] if unit else 1
    cleaned = re.sub(r"[^\d,.\-]", "", cleaned)
    if not re.search(r"\d", cleaned):
        raise CleanError(f"no digits in {value!r}")
    cleaned = _normalise_separators(cleaned, decimal)
    try:
        return Decimal(cleaned) * scale
    except InvalidOperation as error:
        raise CleanError(f"not a number: {value!r}") from error


def _normalise_separators(cleaned: str, decimal: str | None) -> str:
    if decimal is not None:
        thousands = "." if decimal == "," else ","
        return cleaned.replace(thousands, "").replace(decimal, ".")
    commas, dots = cleaned.count(","), cleaned.count(".")
    if commas and dots:
        decimal_sep = "," if cleaned.rfind(",") > cleaned.rfind(".") else "."
        return _normalise_separators(cleaned, decimal_sep)
    if commas:
        return cleaned.replace(",", "") if commas > 1 else cleaned.replace(",", ".")
    if dots > 1:
        return cleaned.replace(".", "")
    return cleaned


def multiply(value: Any, by: float | int | str) -> Decimal | None:
    result = number(value)
    return None if result is None else result * Decimal(str(by))


def millions(value: Any, max_millions: float = 100000) -> Decimal | None:
    """Amount from a column that is meant to be in millions but sometimes holds the full amount.

    A value above `max_millions` cannot be an amount in millions, so it is taken as already in units.
    """
    result = number(value)
    if result is None:
        return None
    return result if result > Decimal(str(max_millions)) else result * 1_000_000


def title_case(value: Any) -> str | None:
    result = text(value)
    return None if result is None else result.casefold().title()


def integer(value: Any) -> int | None:
    result = number(value)
    if result is None:
        return None
    if result != result.to_integral_value():
        raise CleanError(f"not a whole number: {value!r}")
    return int(result)


def bool_pl(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    result = lower(value)
    if result is None:
        return None
    if result in {"tak", "t", "true", "yes", "y", "1"}:
        return True
    if result in {"nie", "n", "false", "no", "0"}:
        return False
    raise CleanError(f"not a yes/no value: {value!r}")


def nip(value: Any) -> str | None:
    """Polish tax number: ten digits with a valid checksum, without dashes or the PL prefix."""
    result = text(value)
    if result is None:
        return None
    digits = re.sub(r"[\s-]", "", result.upper().removeprefix("PL"))
    if not re.fullmatch(r"\d{10}", digits):
        raise CleanError(f"NIP must have 10 digits: {value!r}")
    weights = (6, 5, 7, 2, 3, 4, 5, 6, 7)
    checksum = sum(int(d) * w for d, w in zip(digits, weights, strict=False)) % 11
    if checksum == 10 or checksum != int(digits[9]):
        raise CleanError(f"NIP checksum does not match: {value!r}")
    return digits


def cpv_codes(value: Any) -> list[str] | None:
    """`15810000-9 (Pieczywo),15811100-7 (Chleb)` to the list of codes, in order and without repeats."""
    result = text(value)
    if result is None:
        return None
    return list(dict.fromkeys(re.findall(r"\d{8}-\d", result))) or None


# A 2021-2027 EU-funds call number: programme, priority, action, institution kind and number, call, year. Links
# carry it as a slug (feng0101-ip01-00426, fepk-08-01-iz-00-001-24, felu.08.05-iz.00-003-26). Exactly three digits
# for the call: four (-0001/23) make a project's number, which must not merge the calls it runs.
CALL_CODE = re.compile(
    r"(?<![a-z0-9])(fe[a-z]{2,4}|kpo[a-z]{0,2})[.-]?(\d{2})[.-]?(\d{2})-([a-z]{2})[.-]?(\d{2})-(\d{3})[/-]?(?:20)?(\d{2})(?!\d)",
    re.IGNORECASE,
)


def call_code(value: Any) -> str | None:
    """The first call number in a title or a link, written the official way (`FENG.01.01-IP.01-004/26`)."""
    result = text(value)
    if result is None:
        return None
    found = CALL_CODE.search(result)
    if found is None:
        return None
    programme, priority, action, kind, institution, number, year = found.groups()
    return f"{programme.upper()}.{priority}.{action}-{kind.upper()}.{institution}-{number}/{year}"


def url(value: Any) -> str | None:
    """Canonical http(s) URL: unwraps Outlook safe links, drops fragments and tracking parameters."""
    result = text(value)
    if result is None:
        return None
    if result.lower().startswith("www."):
        result = "https://" + result
    parts = urlsplit(result)
    if "safelinks.protection.outlook.com" in parts.netloc.lower():
        inner = dict(parse_qsl(parts.query)).get("url")
        if not inner:
            return None
        return url(unquote(inner))
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith(TRACKING_PARAMS)]
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, urlencode(sorted(query)), ""))


ISO = re.compile(
    r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})"
    r"(?:[T ](?P<h>\d{2}):(?P<mi>\d{2})(?::(?P<s>\d{2})(?:[.,](?P<f>\d+))?)?)?"
    r"\s*(?P<tz>Z|[+-]\d{2}(?::?\d{2})?)?"
)
DMY = re.compile(r"(?P<d>\d{1,2})[./-](?P<m>\d{1,2})[./-](?P<y>\d{4})")
ROMAN = re.compile(r"(?P<d>\d{1,2})\s+(?P<m>[IVX]{1,4})\s+(?P<y>\d{4})")
WORDS = re.compile(r"(?P<d>\d{1,2})\s+(?P<m>[a-ząćęłńóśźż]+)\s+(?P<y>\d{4})", re.IGNORECASE)
QUARTER = re.compile(r"(?P<q>IV|III|II|I|[1-4])\s*(?:kwarta[łl]|kw\.?)\s*(?P<y>\d{4})", re.IGNORECASE)
MONTH_YEAR = re.compile(r"(?P<m>[a-ząćęłńóśźż]+)\s+(?P<y>\d{4})", re.IGNORECASE)


def _calendar(year: int, month: int, day: int, original: Any) -> date:
    try:
        return date(year, month, day)
    except ValueError as error:
        raise CleanError(f"not a calendar date: {original!r}") from error


def _period_bounds(raw: str) -> tuple[date, date] | None:
    """First and last day of a quarter (`IV kwartał 2026`) or a month (`grudzień 2026`) written in `raw`."""
    quarters = list(QUARTER.finditer(raw))
    if len(quarters) == 1:
        quarter, year = QUARTER_NUMBERS[quarters[0]["q"].upper()], int(quarters[0]["y"])
        last_month = 3 * quarter
        return date(year, last_month - 2, 1), date(year, last_month, monthrange(year, last_month)[1])
    if len(quarters) > 1:
        return None
    month_year = MONTH_YEAR.fullmatch(raw)
    if month_year and (month := POLISH_MONTHS.get(month_year["m"].casefold())):
        year = int(month_year["y"])
        return date(year, month, 1), date(year, month, monthrange(year, month)[1])
    return None


def _parse_date(raw: str, edge: str, period: str | None, tz: ZoneInfo) -> datetime:
    iso = ISO.fullmatch(raw)
    if iso:
        day = _calendar(int(iso["y"]), int(iso["m"]), int(iso["d"]), raw)
        # A spreadsheet date cell arrives as midnight without a zone; for the end of a period that means the whole day
        midnight_cell = (
            iso["h"] == "00"
            and iso["mi"] == "00"
            and iso["s"] in (None, "00")
            and set(iso["f"] or "0") == {"0"}
            and not iso["tz"]
        )
        if iso["h"] is None or (midnight_cell and edge == "end"):
            moment = time(23, 59, 59) if edge == "end" else time(0, 0)
        else:
            fraction = (iso["f"] or "0")[:6].ljust(6, "0")
            moment = time(int(iso["h"]), int(iso["mi"]), int(iso["s"] or 0), int(fraction))
        stamp = datetime.combine(day, moment)
        # An offset after a bare date (`2019-03-08+01:00`) only says where the date was written, so the
        # day is read in the default zone; with a time of day the offset is part of the instant
        if iso["tz"] == "Z" and iso["h"] is not None:
            return stamp.replace(tzinfo=UTC)
        if iso["tz"] and iso["tz"] != "Z" and iso["h"] is not None:
            sign = 1 if iso["tz"][0] == "+" else -1
            digits = iso["tz"][1:].replace(":", "")
            return stamp.replace(tzinfo=timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:] or 0))))
        return stamp.replace(tzinfo=tz)
    day: date | None = None
    if match := DMY.fullmatch(raw):
        day = _calendar(int(match["y"]), int(match["m"]), int(match["d"]), raw)
    elif match := ROMAN.fullmatch(raw):
        month = ROMAN_MONTHS.get(match["m"].upper())
        if month:
            day = _calendar(int(match["y"]), month, int(match["d"]), raw)
    elif match := WORDS.fullmatch(raw):
        month = POLISH_MONTHS.get(match["m"].casefold())
        if month:
            day = _calendar(int(match["y"]), month, int(match["d"]), raw)
    elif period and (bounds := _period_bounds(raw)):
        day = bounds[0] if period == "start" else bounds[1]
    if day is None:
        raise CleanError(f"unrecognised date: {raw!r}")
    return datetime.combine(day, time(23, 59, 59) if edge == "end" else time(0, 0), tzinfo=tz)


def date_value(
    value: Any, edge: str | None = None, period: str | None = None, tz: str = DEFAULT_TZ, as_date: bool = False
) -> datetime | date | None:
    """Timestamp with time zone from ISO, `31.12.2026`, `9 XII 2026` or `9 grudnia 2026`.

    A date without a time becomes the start of that day, or its last second with `edge: end`. Text without a
    year or with an impossible day raises CleanError. `period: start | end` also accepts a quarter
    (`IV kwartał 2026`) or a month (`grudzień 2026`) and maps it to its first or last day, which implies the
    same `edge`; without it such text is not a date.
    """
    if value is None:
        return None
    edge = edge or period or "start"
    zone = ZoneInfo(tz)
    if isinstance(value, datetime):
        result = value if value.tzinfo else value.replace(tzinfo=zone)
    elif isinstance(value, date):
        result = datetime.combine(value, time(23, 59, 59) if edge == "end" else time(0, 0), tzinfo=zone)
    else:
        cleaned = text(value)
        if cleaned is None:
            return None
        result = _parse_date(cleaned, edge, period, zone)
    return result.astimezone(zone).date() if as_date else result


def is_period(value: Any) -> bool | None:
    """True for a quarter or a month used as a date (`IV kwartał 2026`, `grudzień 2026`), False for anything else."""
    cleaned = text(value)
    return None if cleaned is None else _period_bounds(cleaned) is not None


def pl_range(value: Any, part: str, period: str | None = None) -> datetime | None:
    """One end of `od 9 XII 2024 do 10 I 2025`. `part` is `start` or `end`.

    Text that is a single date instead of a range is read as that date, so a column that holds both works.
    """
    cleaned = text(value)
    if cleaned is None:
        return None
    found = re.fullmatch(r"(?:od\s+)?(?P<a>.+?)\s+do\s+(?P<b>.+)", cleaned, re.IGNORECASE)
    if not found:
        return date_value(cleaned, edge=part, period=period)
    return date_value(found["a" if part == "start" else "b"], edge=part, period=period)


REGISTRY: dict[str, Callable[..., Any]] = {
    "text": text,
    "lower": lower,
    "upper": upper,
    "null_if": null_if,
    "strip_html": strip_html,
    "truncate": truncate,
    "regex_extract": regex_extract,
    "regex_replace": regex_replace,
    "matches": matches,
    "first_text": first_text,
    "first": first,
    "default": default,
    "join": join,
    "split": split,
    "json_path": json_path,
    "number": number,
    "multiply": multiply,
    "millions": millions,
    "title_case": title_case,
    "integer": integer,
    "bool_pl": bool_pl,
    "nip": nip,
    "cpv_codes": cpv_codes,
    "call_code": call_code,
    "url": url,
    "date": date_value,
    "is_period": is_period,
    "pl_range": pl_range,
}


def _split_step(step: str | dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if isinstance(step, str):
        return step, {}
    if len(step) != 1:
        raise ValueError(f"a step is one function name or a mapping with one key: {step!r}")
    name, args = next(iter(step.items()))
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError(f"arguments of {name} must be a mapping: {args!r}")
    return name, args


def validate_steps(table: str, column: str, steps: list[str | dict[str, Any]]) -> None:
    for step in steps:
        name, args = _split_step(step)
        function = REGISTRY.get(name)
        if function is None:
            raise ValueError(f"{table}.{column}: unknown cleaning step {name!r}")
        parameters = inspect.signature(function).parameters
        for argument in args:
            if argument not in list(parameters)[1:]:
                raise ValueError(f"{table}.{column}: {name} has no argument {argument!r}")
        required = [p.name for p in list(parameters.values())[1:] if p.default is inspect.Parameter.empty]
        for argument in required:
            if argument not in args:
                raise ValueError(f"{table}.{column}: {name} needs argument {argument!r}")


def apply_steps(value: Any, steps: list[str | dict[str, Any]]) -> Any:
    for step in steps:
        name, args = _split_step(step)
        value = REGISTRY[name](value, **args)
    return value


def derive_value(spec: dict[str, Any], row: dict[str, Any], current: Any = None) -> Any:
    """Value of a derived column.

    `{format: "xlsx:{a}:{b}"}`, `{hash: [a, b]}`, `{if_set: a, value: x}`, `{coalesce: [a, b]}` or
    `{case: [{if_set: a, value: x}, ...]}`; None when the inputs are empty.
    `then: [steps]` cleans the result, and `only_if_empty: true` keeps the value the column already has.
    `when: {column: value, ...}` applies the rule only to rows where every column has that value; the other
    rows keep what the column already has.
    """
    if spec.get("only_if_empty") and current is not None:
        return current
    if any(row.get(column) != value for column, value in (spec.get("when") or {}).items()):
        return current
    value = _derive(spec, row)
    if value is not None and spec.get("then"):
        value = apply_steps(value, spec["then"])
    return value


def _derive(spec: dict[str, Any], row: dict[str, Any]) -> Any:
    if "format" in spec:
        template = spec["format"]
        names = re.findall(r"{(\w+)}", template)
        if all(row.get(name) in (None, "") for name in names):
            return None
        return template.format_map({name: "" if row.get(name) is None else row[name] for name in names})
    if "hash" in spec:
        parts = [str(row.get(name)).casefold() if row.get(name) is not None else "" for name in spec["hash"]]
        if not any(parts):
            return None
        return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]
    if "if_set" in spec:
        return spec["value"] if row.get(spec["if_set"]) is not None else None
    if "coalesce" in spec:
        return next((row[name] for name in spec["coalesce"] if row.get(name) is not None), None)
    if "case" in spec:
        # The first branch whose column is set decides: [{if_set: col, value: x}, ...]
        return next((branch["value"] for branch in spec["case"] if row.get(branch["if_set"]) is not None), None)
    raise ValueError(f"derive supports `format`, `hash`, `if_set`, `coalesce` and `case`: {spec!r}")
