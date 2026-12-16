"""Corrections by hand (source `corrections`, migration 022): a CSV in the landing zone that blocks or sets a
criterion of a call's offer before gold chooses the best fact. One transaction per test, rolled back."""

import uuid
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.contracts import load_contracts
from app.core.parsers import parse_records
from tests.test_extract_calls import apply, mart_offer, offer  # noqa: F401  (offer is a fixture)

CONTRACT = load_contracts()["corrections"]
HEADER = "call;code;action;operator;value_text;value_num;value_num_to;note"


def csv(*rows: str) -> bytes:
    # What Excel with Polish settings saves: semicolons, a BOM
    return ("﻿" + "\r\n".join([HEADER, *rows]) + "\r\n").encode("utf-8")


def code() -> str:
    return f"FENG.01.01-IP.01-{uuid.uuid4().int % 1000:03d}/26"


def criteria(conn: Connection, number: str, code: str) -> list:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_criterion")
    return conn.execute(
        text(
            "SELECT m.operator, m.value_text, m.value_num, m.strictness, m.confidence, m.value_origin, m.evidence "
            "FROM gold.mart_criterion m JOIN silver.call c USING (offer_id) "
            "WHERE c.call_number = :n AND m.code = :code ORDER BY m.value_text"
        ),
        {"n": number, "code": code},
    ).all()


def test_the_file_reads_as_excel_saves_it() -> None:
    [record] = parse_records(CONTRACT, csv("FENG.01.01-IP.01-004/26;size;SET;in;micro;;;sprawdzone w regulaminie"))
    assert {k: v for k, v in record.items() if k != "_row"} == {
        "call": "FENG.01.01-IP.01-004/26",
        "code": "size",
        "action": "SET",
        "operator": "in",
        "value_text": "micro",
        "value_num": "",
        "value_num_to": "",
        "note": "sprawdzone w regulaminie",
    }


def test_a_set_value_replaces_what_the_listing_states(conn: Connection, land, offer) -> None:
    number = offer(for_sme=True, origin="column", call_code=(call := code()))
    assert {row.value_text for row in criteria(conn, number, "SIZE")} == {"micro", "small", "medium"}

    land(CONTRACT, csv(f"{call};size;set;in;micro;;;regulamin § 3: tylko mikro", f"{call};SIZE;set;in;small;;;"))

    assert [tuple(row) for row in criteria(conn, number, "SIZE")] == [
        ("in", "micro", None, "hard", "column", "correction", "regulamin § 3: tylko mikro"),
        ("in", "small", None, "hard", "column", "correction", None),
    ]


def test_a_block_removes_the_code_of_every_confidence(conn: Connection, land, offer) -> None:
    number = offer()
    apply(conn, number, sizes={"values": ["micro"], "confidence": "document", "evidence": "x",
                               "document_url": "https://example.test/r.pdf"})
    assert criteria(conn, number, "SIZE")

    land(CONTRACT, csv(f"{number};SIZE;block;;;;;model źle przeczytał"))

    assert criteria(conn, number, "SIZE") == []


def test_a_row_missing_from_the_next_file_stops_counting(conn: Connection, land, offer) -> None:
    number = offer(for_sme=True, origin="column")
    other = offer()
    land(CONTRACT, csv(f"{number};SIZE;block;;;;;"), landed_at="2026-11-22T12:00:00+00:00")
    assert criteria(conn, number, "SIZE") == []

    land(CONTRACT, csv(f"{other};SIZE;block;;;;;"), landed_at="2026-11-23T12:00:00+00:00")

    assert {row.confidence for row in criteria(conn, number, "SIZE")} == {"column"}
    assert conn.execute(
        text("SELECT is_active FROM silver.fact_override WHERE call = :n"), {"n": number}
    ).scalar_one() is False


def test_numbers_use_a_decimal_comma(conn: Connection, land, offer) -> None:
    number = offer()
    land(CONTRACT, csv(f"{number};PROJECT_VALUE;set;gte;;1 500 000,50;;"))
    [row] = criteria(conn, number, "PROJECT_VALUE")
    assert (row.operator, row.value_num) == ("gte", Decimal("1500000.50"))


def test_a_correction_counts_for_the_whole_offer(conn: Connection, land, offer) -> None:
    # Two listings of one offer: the correction names one, the other cannot bring the fact back
    url = f"https://example.test/{uuid.uuid4()}"
    first = offer(for_sme=True, origin="column", canonical_url=url)
    second = offer(for_sme=True, origin="column", canonical_url=url)
    conn.execute(
        text("UPDATE silver.call SET offer_id = (SELECT offer_id FROM silver.call WHERE call_number = :a) "
             "WHERE call_number = :b"),
        {"a": first, "b": second},
    )

    land(CONTRACT, csv(f"{second};SIZE;set;in;small;;;", f"{first};SIZE;set;in;micro;;;"))

    assert {row.value_text for row in criteria(conn, first, "SIZE")} == {"micro", "small"}


def test_a_region_set_by_hand_is_the_offers_region(conn: Connection, land, offer) -> None:
    number = offer()
    apply(conn, number, regions={"values": ["mazowieckie"], "confidence": "llm", "evidence": "x"})
    land(CONTRACT, csv(f"{number};REGION;set;in;podlaskie;;;"))

    row = mart_offer(conn, number)

    assert (row["regions"], row["regions_confidence"]) == (["podlaskie"], "correction")
    assert row["ai_fields"].get("regions") is None


def test_a_blocked_region_leaves_the_offer_without_one(conn: Connection, land, offer) -> None:
    number = offer()
    apply(conn, number, regions={"values": ["mazowieckie"], "confidence": "llm", "evidence": "x"})
    land(CONTRACT, csv(f"{number};REGION;block;;;;;"))

    row = mart_offer(conn, number)

    assert (row["regions"], row["regions_confidence"]) == ([], None)


def test_a_correction_of_an_unknown_call_is_listed(conn: Connection, land) -> None:
    land(CONTRACT, csv("FENG.09.09-XX.09-999/99;SIZE;block;;;;;literówka?"))
    rows = conn.execute(text("SELECT call, code, note FROM ops.v_unmatched_corrections")).all()
    assert ("FENG.09.09-XX.09-999/99", "SIZE", "literówka?") in [tuple(row) for row in rows]


def test_a_row_without_an_action_it_knows_is_rejected(conn: Connection, land, offer) -> None:
    number = offer()
    file_id = land(CONTRACT, csv(f"{number};SIZE;remove;;;;;", f"{number};SIZE;block;;;;;"))
    assert conn.execute(
        text("SELECT action FROM silver.fact_override WHERE call = :n AND is_active"), {"n": number}
    ).scalars().all() == ["block"]
    assert conn.execute(text("SELECT count(*) FROM ops.rejected_rows WHERE file_id = :f"), {"f": file_id}).scalar_one() == 1
