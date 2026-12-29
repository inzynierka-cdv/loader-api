"""Every call a file lists gets a listing of its own, and keeps it (docs/plan-refaktor-silver.md, P0.1).

The tests marked `loses_calls` describe the behaviour the refactor has to bring. Today silver.call is keyed by a hash of
a few columns, so they fail; `strict` makes the suite fail as soon as one of them passes, which is when its mark goes.
Only a failed assertion counts as the expected failure: an error in the test itself still shows.
"""

import io
import json
from collections.abc import Callable
from typing import Any

import pytest
from conftest import fixture_bytes
from openpyxl import load_workbook
from sqlalchemy import Connection, text

from app.core.offer_resolution import resolve_offers
from app.core.registry import CONTRACTS
from scripts.collision_report import measure

loses_calls = pytest.mark.xfail(strict=True, raises=AssertionError, reason="silver.call is keyed by call_number")

NAREW = "%N.A.R.E.W.%"
LATER = "2026-11-23T12:00:00+00:00"


def regional(change: Callable[[Any], None]) -> bytes:
    """The regional workbook with its Podlaskie sheet changed."""
    workbook = load_workbook(io.BytesIO(fixture_bytes("xlsx_regionalne.xlsx")))
    change(workbook["Podlaskie"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def narew_rows(sheet: Any) -> list[int]:
    return [
        row[0].row for row in sheet.iter_rows() if any("N.A.R.E.W." in str(cell.value) for cell in row)
    ]


def swap_narew(sheet: Any) -> None:
    first, second = narew_rows(sheet)
    for a, b in zip(sheet[first], sheet[second], strict=True):
        a.value, b.value = b.value, a.value
        # A cell's hyperlink moves with it: the parser reads the link from there
        a_link, b_link = (cell.hyperlink.target if cell.hyperlink else None for cell in (a, b))
        a.hyperlink, b.hyperlink = b_link, a_link


def offers(conn: Connection, institution: str = NAREW) -> dict[int, int]:
    """Budget -> offer of the institution's listings, after resolution."""
    resolve_offers(conn)
    rows = conn.execute(
        text("SELECT budget_pln, offer_id FROM silver.call WHERE source = 'xlsx' AND institution_name LIKE :name"),
        {"name": institution},
    ).all()
    assert len({row.budget_pln for row in rows}) == len(rows)
    return {int(row.budget_pln): row.offer_id for row in rows}


def count(conn: Connection, where: str) -> int:
    return conn.execute(text(f"SELECT count(*) FROM silver.call WHERE {where}")).scalar_one()


@loses_calls
@pytest.mark.parametrize("swapped", [False, True])
def test_two_calls_with_one_name_and_date_are_two_offers(conn: Connection, land, swapped: bool) -> None:
    land(CONTRACTS["xlsx"], regional(swap_narew if swapped else lambda sheet: None))

    found = offers(conn)

    assert set(found) == {520_000, 3_660_000}
    assert len(set(found.values())) == 2


@loses_calls
def test_the_same_rows_in_another_order_keep_their_offers(conn: Connection, land) -> None:
    land(CONTRACTS["xlsx"], "xlsx_regionalne.xlsx")
    before, listings = offers(conn), count(conn, "source = 'xlsx'")
    assert len(before) == 2

    land(CONTRACTS["xlsx"], "xlsx_regionalne.xlsx", landed_at=LATER)
    assert offers(conn) == before
    land(CONTRACTS["xlsx"], regional(swap_narew), landed_at="2026-11-24T12:00:00+00:00")
    assert offers(conn) == before
    assert count(conn, "source = 'xlsx'") == listings


@loses_calls
def test_a_renamed_call_with_a_new_link_stays_one_listing(conn: Connection, land) -> None:
    def keep_one(sheet: Any) -> None:
        sheet.delete_rows(narew_rows(sheet)[1])

    def rename(sheet: Any) -> None:
        keep_one(sheet)
        (row,) = narew_rows(sheet)
        for cell in sheet[row]:
            if cell.value == "Lokalna kultura i turystyka":
                cell.value = "Lokalna kultura i turystyka (EFRR)"
            elif "stowarzyszenienarew.org.pl" in str(cell.value):
                cell.value = cell.hyperlink = "https://stowarzyszenienarew.org.pl/300/nabor.html"

    land(CONTRACTS["xlsx"], regional(keep_one))
    before = offers(conn)
    assert len(before) == 1

    land(CONTRACTS["xlsx"], regional(rename), landed_at=LATER)

    assert offers(conn) == before
    assert count(conn, "institution_name LIKE '%N.A.R.E.W.%' AND title LIKE '%(EFRR)'") == 1


@loses_calls
def test_calls_told_apart_only_by_an_unmapped_column_stay_apart(conn: Connection, land) -> None:
    land(CONTRACTS["feng"], "feng_paih.xlsx")
    assert count(conn, "source = 'feng' AND title = 'Innostart'") == 3


@loses_calls
def test_two_cascade_calls_of_one_topic_stay_apart(conn: Connection, land) -> None:
    land(CONTRACTS["sedia"], "sedia_search.json")
    assert count(conn, "call_number LIKE 'sedia:I3-2024-INV2a%'") == 2


def test_a_call_two_worksheets_describe_is_one_listing(conn: Connection, land) -> None:
    land(CONTRACTS["xlsx"], "xlsx_krajowe.xlsx")
    assert count(conn, "source = 'xlsx' AND title = 'Adaptacja terenów zurbanizowanych do zmian klimatu'") == 1


def test_the_report_reads_the_lost_calls_from_bronze(conn: Connection, land) -> None:
    file_id = land(CONTRACTS["feng"], "feng_paih.xlsx")
    conn.execute(text("UPDATE ops.files SET status = 'PUBLISHED', landed_at = now() WHERE id = :id"), {"id": file_id})

    report = measure(conn, ["feng"])

    feng = report["sources"]["feng"]
    ours = [entry for entry in feng["examples"]["collisions"].values() if entry["file_id"] == file_id]
    assert [entry["calls"] for entry in ours] == [2]
    assert report["links"]["offers_without_links"] >= report["links"]["offers_with_cautious_links"]
    assert {"silver.criterion", "silver.assign_offer"} <= {row["name"] for row in report["state"]["dependencies"]}
    json.dumps(report, default=str)
