"""Fact coverage (app/core/coverage.py, scripts/coverage_report.py)."""

from sqlalchemy import Connection, text

from app.core import coverage
from scripts.coverage_report import report
from tests.test_marts import _offer_id, file_id, offer  # noqa: F401 (fixtures)

OPEN = {"od": "now() - interval '1 day'", "do": "now() + interval '30 days'"}


def _refresh(conn: Connection) -> None:
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_offer")
    conn.exec_driver_sql("REFRESH MATERIALIZED VIEW gold.mart_criterion")


def _change(before: list[dict], after: list[dict], source: str, fact: str, field: str) -> int:
    """The dev database holds other offers too, so the test compares counts before and after."""

    def value(rows: list[dict]) -> int:
        row = next((r for r in rows if r["source"] == source and r["fact"] == fact), None)
        return (row or {}).get(field) or 0

    return value(after) - value(before)


def test_a_new_offer_counts_for_its_source_and_the_total(conn: Connection, offer) -> None:
    _refresh(conn)
    before = coverage.measure(conn)
    number = offer("portal", **OPEN)
    conn.execute(
        text(
            "UPDATE silver.call SET for_sme = true, for_sme_origin = 'source_filter', region = 'mazowieckie', "
            "call_type = 'konkurs', _row_hash = 'covered' WHERE call_number = :n"
        ),
        {"n": number},
    )
    offer("portal", od="now() - interval '10 days'", do="now() - interval '1 day'")  # closed: not counted
    _refresh(conn)
    after = coverage.measure(conn)

    for source in ("portal", coverage.ALL):
        assert _change(before, after, source, "size", "offers") == 1
        assert _change(before, after, source, "size", "known") == 1
        assert _change(before, after, source, "size", "hard") == 1
        assert _change(before, after, source, "region", "hard") == 1
        assert _change(before, after, source, "selection_mode", "known") == 1
        assert _change(before, after, source, "pkd", "known") == 0
        assert _change(before, after, source, "own_page", "known") == 0


def test_a_snapshot_is_kept_under_its_label_and_replaced(conn: Connection) -> None:
    rows = [{"source": "all", "fact": "size", "offers": 10, "known": 5, "hard": 2}]
    coverage.save(conn, "test-label", rows)
    coverage.save(conn, "test-label", [rows[0] | {"known": 6}])
    assert coverage.load(conn, "test-label") == [rows[0] | {"known": 6}]


def test_report_shows_shares_and_the_change_since_a_snapshot() -> None:
    rows = [
        {"source": "all", "fact": "size", "offers": 10, "known": 5, "hard": 2},
        {"source": "sedia", "fact": "size", "offers": 4, "known": 1, "hard": 0},
        {"source": "all", "fact": "themes", "offers": 10, "known": 7, "hard": None},
        {"source": "sedia", "fact": "themes", "offers": 4, "known": 4, "hard": None},
    ]
    before = [{"source": "all", "fact": "size", "offers": 10, "known": 3, "hard": 1}]
    printed = report(rows, before)
    assert "Live offers: 10 (sedia 4); before: 10" in printed
    assert "50/20 (+20/+10)" in printed
    assert "25/0 (new)" in printed
    assert "70 (new)" in printed
    assert "70" in report(rows) and "(new)" not in report(rows)
