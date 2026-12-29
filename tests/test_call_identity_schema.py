"""Migration 027: the tables of a listing's identity, next to the keys silver.call has today."""

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.core.registry import CONTRACTS

_OBSERVE = text(
    "INSERT INTO silver.call_observation "
    "(source, _file_id, batch, record_num, call_number, fingerprint, call_id, rule, candidates, observed_at) "
    "VALUES ('feng', :file, '2026-11-22', :num, 'feng:x', :print, :call, 'new', CAST(:candidates AS bigint[]), now())"
)


@pytest.fixture
def loaded(conn: Connection, land) -> tuple[int, list[int]]:
    """A loaded file and the call_id of its listings."""
    file_id = land(CONTRACTS["feng"], "feng_paih.xlsx")
    ids = conn.execute(text("SELECT call_id FROM silver.call WHERE _file_id = :id ORDER BY 1"), {"id": file_id})
    return file_id, list(ids.scalars())


def test_every_listing_gets_an_id_that_an_upsert_keeps(conn: Connection, land, loaded) -> None:
    _, before = loaded
    assert len(before) == len(set(before)) == 12 and None not in before

    again = land(CONTRACTS["feng"], "feng_paih.xlsx", landed_at="2026-11-23T12:00:00+00:00")

    after = conn.execute(text("SELECT call_id FROM silver.call WHERE _file_id = :id ORDER BY 1"), {"id": again})
    assert list(after.scalars()) == before


def test_a_record_is_observed_once_per_batch(conn: Connection, loaded) -> None:
    file_id, ids = loaded
    row = {"file": file_id, "num": 1, "print": "a", "call": ids[0], "candidates": []}
    conn.execute(_OBSERVE, row)
    with pytest.raises(IntegrityError), conn.begin_nested():
        conn.execute(_OBSERVE, row)


def test_an_ambiguous_call_is_listed_until_someone_decides(conn: Connection, loaded) -> None:
    file_id, ids = loaded
    conn.execute(_OBSERVE, {"file": file_id, "num": 1, "print": "clear", "call": ids[0], "candidates": []})
    conn.execute(_OBSERVE, {"file": file_id, "num": 2, "print": "unclear", "call": ids[1], "candidates": ids[2:4]})
    listed = text("SELECT fingerprint, candidates FROM ops.v_ambiguous_calls WHERE _file_id = :id")
    assert [tuple(row) for row in conn.execute(listed, {"id": file_id})] == [("unclear", ids[2:4])]

    conn.execute(
        text(
            "INSERT INTO silver.call_match_decision (source, fingerprint, action, call_id, note) "
            "VALUES ('feng', 'unclear', 'same', :call, 'test')"
        ),
        {"call": ids[2]},
    )
    assert conn.execute(listed, {"id": file_id}).all() == []


def test_one_old_key_may_name_several_listings(conn: Connection, loaded) -> None:
    _, ids = loaded
    insert = text(
        "INSERT INTO silver.call_identifier (source, scheme, value, call_id, first_seen_at, last_seen_at) "
        "VALUES ('feng', 'call_number', 'feng:old', :call, now(), now())"
    )
    conn.execute(insert, [{"call": ids[0]}, {"call": ids[1]}])
    found = conn.execute(text("SELECT count(*) FROM silver.call_identifier WHERE value = 'feng:old'")).scalar_one()
    assert found == 2


def test_deleting_a_listing_keeps_what_was_seen_but_not_against_a_decision(conn: Connection, loaded) -> None:
    file_id, ids = loaded
    conn.execute(_OBSERVE, {"file": file_id, "num": 1, "print": "a", "call": ids[0], "candidates": []})
    conn.execute(text("DELETE FROM silver.call WHERE call_id = :id"), {"id": ids[0]})
    seen = conn.execute(text("SELECT call_id FROM silver.call_observation WHERE _file_id = :id"), {"id": file_id})
    assert seen.scalars().all() == [None]

    conn.execute(
        text(
            "INSERT INTO silver.call_match_decision (source, fingerprint, action, call_id, note) "
            "VALUES ('feng', 'b', 'same', :call, 'test')"
        ),
        {"call": ids[1]},
    )
    with pytest.raises(IntegrityError), conn.begin_nested():
        conn.execute(text("DELETE FROM silver.call WHERE call_id = :id"), {"id": ids[1]})
