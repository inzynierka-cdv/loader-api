import io
import json
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection, text

from app.core.contracts import Contract
from app.core.parsers import parse_records
from app.core.processing import load_records
from app.db.session import engine

FIXTURES = Path(__file__).with_name("fixtures")


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def file_meta(file_id: int = 1, run_id: str = "run-1", landed_at: str = "2026-11-22T12:00:00+00:00") -> dict[str, Any]:
    return {
        "run_id": run_id,
        "source_url": "https://example.test/file",
        "landed_at": landed_at,
        "bucket": "test",
        "path": "landing/test/2026-11-22/file",
        "generation": "1",
        "file_id": file_id,
    }


@pytest.fixture
def conn() -> Iterator[Connection]:
    # Everything rolls back, so the tests leave the dev database untouched
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@pytest.fixture
def land(conn: Connection) -> Callable[..., int]:
    """`land(contract, fixture_name_or_bytes, run_id=..., landed_at=...)`: register a file, parse it and merge it."""

    # The dev database may already store a later observation of the same key. The first load of a source
    # in a test hides those rows; the rollback puts them back. A later load in the same test must not.
    cleared: set[str] = set()

    def _land(
        contract: Contract,
        content: str | bytes,
        run_id: str = "run-1",
        landed_at: str = "2026-11-22T12:00:00+00:00",
        meta: dict[str, Any] | None = None,
    ) -> int:
        if contract.source not in cleared:
            for spec in contract.core:
                source = spec.constants.get("source")
                if source:
                    conn.execute(text(f"DELETE FROM {spec.table} WHERE source = :source"), {"source": source})
            cleared.add(contract.source)
        data = fixture_bytes(content) if isinstance(content, str) else content
        file_id = conn.execute(
            text(
                "INSERT INTO ops.files (source, bucket, path, generation) "
                "VALUES (:source, 'test', :path, '1') RETURNING id"
            ),
            {"source": contract.source, "path": str(uuid.uuid4())},
        ).scalar_one()
        # `meta`: the object metadata ingest sets, such as the facet a portal list was searched by
        merged = {**file_meta(file_id, run_id, landed_at), **(meta or {})}
        records = parse_records(contract, data, merged["source_url"])
        with conn.begin_nested():
            load_records(conn, file_id, contract, records, merged)
        return file_id

    return _land


def pdf_without_text(pages: int = 2) -> bytes:
    """What a scanner gives, less the image: pages and no text layer."""
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def jsonl(*records: dict[str, Any]) -> bytes:
    return "\n".join(json.dumps(record) for record in records).encode()
