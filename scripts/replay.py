"""Rebuild silver with the contracts as they are now, from what was already loaded (replay from the raw layer).

A contract change reaches only the files loaded after it. This applies it to the files loaded before:

    python -m scripts.replay --source sedia --source xlsx      # from the records in bronze
    python -m scripts.replay --all                             # every source with core tables, except call_page
    python -m scripts.replay --source xlsx --reparse           # parse the landed files again
    python -m scripts.replay --source xlsx --reparse --raw-dir tests/fixtures

Bronze holds the parser's output as it was on the day of the load. A change to the mapping, cleaning or derived
columns replays from it. A change to the parser (worksheet layouts, page selectors) needs --reparse: each file is
read again from landing (bucket, path, generation; landing is never rewritten). The local emulator keeps no files,
so --raw-dir names folders where a file with the same SHA-256 stands in for the landed one: equal content, equal
file. The new parse is appended to bronze as a later batch of the same file (bronze is never rewritten) when it
differs from the last one, and replay reads only the latest batch.

Each file is one transaction under the source's advisory lock, in the order the files landed: a newer file wins over
an older one exactly as when they first arrived (the upsert keeps the row with the latest event time). Rejected rows
are only counted, ops.rejected_rows keeps those of the first load, and ops.files.contract_sha256 says which contract
built the file's silver rows. A file the current contract refuses, or whose landed file cannot be found, stays as it
was and is reported. Rows the current contract no longer builds (a hashed key whose fields changed) are reported as
orphans and stay, unless --drop-orphans deletes them. Refresh the marts afterwards (python -m scripts.refresh_marts).
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from google.cloud import storage
from sqlalchemy import Connection, RowMapping, text

from app.core.contracts import Contract, TableSpec
from app.core.db_load import load_raw
from app.core.load_modes import apply_load_mode
from app.core.parsers import ParseError, parse_records
from app.core.processing import RejectedFile, build_table, check_quality
from app.core.registry import CONTRACTS, register_sources
from app.db.session import engine
from app.handlers.new_file import file_meta

_FILES = text(
    """
    SELECT id, bucket, path, generation, sha256, object_metadata, COALESCE(landed_at, received_at) AS landed_at
    FROM ops.files
    WHERE source = :source AND status IN ('CORE_MERGED', 'PUBLISHED')
    ORDER BY COALESCE(landed_at, received_at), id
    """
)


class Unavailable(Exception):
    """The landed file is neither in the bucket nor in the folders given."""


def loaded_files(conn: Connection, source: str) -> list[RowMapping]:
    """The source's files whose records reached silver, in the order they landed."""
    return list(conn.execute(_FILES, {"source": source}).mappings().all())


def latest_batch(conn: Connection, contract: Contract, file_id: int) -> list[Any]:
    """The file's records in bronze; after a reparse, those of the latest parse."""
    return list(
        conn.execute(
            text(
                f"SELECT payload FROM {contract.raw_table} WHERE _file_id = :id AND _ingested_at = "
                f"(SELECT max(_ingested_at) FROM {contract.raw_table} WHERE _file_id = :id) ORDER BY _row_num"
            ),
            {"id": file_id},
        ).scalars()
    )


class RawFiles:
    """Landed files: from the bucket, else a file with the same content hash from local folders."""

    def __init__(self, folders: list[Path], client: storage.Client | None = None) -> None:
        self.folders = folders
        self.client = client
        self._by_hash: dict[str, Path] | None = None

    def read(self, file: RowMapping) -> bytes:
        if self.client is not None:
            blob = self.client.bucket(file["bucket"]).get_blob(file["path"], generation=int(file["generation"]))
            if blob is not None:
                return blob.download_as_bytes()
        found = self._index().get((file["sha256"] or "").strip())
        if found is None:
            raise Unavailable(f"{file['path']} is not in the bucket nor in {', '.join(map(str, self.folders)) or '-'}")
        return found.read_bytes()

    def _index(self) -> dict[str, Path]:
        if self._by_hash is None:
            self._by_hash = {}
            for folder in self.folders:
                for path in sorted(folder.rglob("*")):
                    if path.is_file():
                        self._by_hash.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(), path)
        return self._by_hash


def _parse(contract: Contract, content: bytes, url: str | None = None) -> list[Any]:
    """The records of a landed file, as the loader would read it today."""
    if contract.is_manifest:
        try:
            manifest = json.loads(content)
        except ValueError as error:
            raise RejectedFile(f"Invalid JSON: {error}") from error
        if not isinstance(manifest, dict) or manifest.get("manifest_version") not in contract.accept_manifest_versions:
            raise RejectedFile("Unsupported manifest")
        return [manifest]
    try:
        return parse_records(contract, content, url)
    except ParseError as error:
        raise RejectedFile(str(error)) from error


def _orphans(conn: Connection, spec: TableSpec, file_id: int, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows this file wrote last whose key the current contract no longer builds from it.

    A key made of hashed fields changes with them: a renamed constant gives the same call a new call_number, and
    the row under the old one would stay forever, a second offer for the same call. A load from scratch with the
    current contract would never have made it.
    """
    if not (spec.with_file_id and spec.key and spec.load_mode == "upsert"):
        return []
    built = {tuple(row.get(column) for column in spec.key) for row in rows}
    found = conn.execute(
        text(f"SELECT {', '.join(spec.key)} FROM {spec.table} WHERE _file_id = :id"), {"id": file_id}
    ).mappings()
    return [dict(row) for row in found if tuple(row[column] for column in spec.key) not in built]


def replay_file(
    conn: Connection,
    contract: Contract,
    file: RowMapping,
    raw_files: RawFiles | None = None,
    drop_orphans: bool = False,
) -> dict[str, int]:
    """Rebuild one file's silver rows; with `raw_files` from the landed file parsed again, else from bronze.

    Orphans (see _orphans) are counted, and deleted with `drop_orphans`: what hangs on them goes with them (the
    model's facts about a call, an offer only they formed).
    """
    stored = latest_batch(conn, contract, file["id"])
    records = stored
    meta = file_meta(
        file["bucket"],
        file["path"],
        file["generation"],
        file["id"],
        file["object_metadata"] or {},
        file["landed_at"],
        file["sha256"],
    )
    if raw_files is not None:
        records = _parse(contract, raw_files.read(file), meta["source_url"])
        # JSON round trip: what bronze would hold, to tell whether the parse changed
        if json.loads(json.dumps(records, ensure_ascii=False, default=str)) != stored:
            load_raw(conn, contract.raw_table, file["id"], records)
    if contract.is_manifest:
        document: Any = records[0]
    else:
        document = {"file": meta, "records": records}
    tables = {spec.table: build_table(spec, document, file["id"]) for spec in contract.core}
    check_quality(conn, contract, {table: built.rows for table, built in tables.items()})
    orphans = 0
    for spec in contract.core:
        rows = tables[spec.table].rows
        apply_load_mode(conn, spec, rows)
        stale = _orphans(conn, spec, file["id"], rows)
        orphans += len(stale)
        if stale and drop_orphans:
            condition = " AND ".join(f"{column} = :{column}" for column in spec.key)
            conn.execute(text(f"DELETE FROM {spec.table} WHERE {condition}"), stale)
    conn.execute(
        text("UPDATE ops.files SET contract_sha256 = :sha256 WHERE id = :id"),
        {"sha256": contract.sha256, "id": file["id"]},
    )
    return {
        "rows": sum(len(built.rows) for built in tables.values()),
        "rejected": sum(len(built.rejected) for built in tables.values()),
        "orphans": orphans,
    }


def replay_source(contract: Contract, raw_files: RawFiles | None = None, drop_orphans: bool = False) -> dict[str, int]:
    totals = {"files": 0, "rows": 0, "rejected": 0, "orphans": 0, "refused": 0}
    with engine.connect() as conn:
        files = loaded_files(conn, contract.source)
    for file in files:
        try:
            with engine.begin() as conn:
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:source))"), {"source": contract.source})
                counts = replay_file(conn, contract, file, raw_files, drop_orphans)
        except (RejectedFile, Unavailable) as error:
            totals["refused"] += 1
            hint = "" if raw_files is not None or isinstance(error, Unavailable) else " (parsed by an older parser? try --reparse)"
            print(f"  {file['path']}: left as it was: {error}{hint}", file=sys.stderr)
            continue
        totals["files"] += 1
        for name in ("rows", "rejected", "orphans"):
            totals[name] += counts[name]
    return totals


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", action="append", default=[], help="a source to replay; repeat for several")
    parser.add_argument("--all", action="store_true", help="every source with core tables, except call_page")
    parser.add_argument("--reparse", action="store_true", help="parse the landed files again instead of using bronze")
    parser.add_argument(
        "--raw-dir", action="append", default=[], type=Path, help="with --reparse: a folder of files found by content"
    )
    parser.add_argument(
        "--drop-orphans",
        action="store_true",
        help="delete rows the current contract no longer builds (with the model's facts about them)",
    )
    args = parser.parse_args(argv)

    if args.all:
        sources = [name for name, contract in CONTRACTS.items() if contract.core and name != "call_page"]
    else:
        sources = args.source
    if not sources:
        parser.error("name a --source or pass --all")
    unknown = [name for name in sources if name not in CONTRACTS]
    if unknown:
        parser.error(f"no contract for {', '.join(unknown)}")
    if args.raw_dir and not args.reparse:
        parser.error("--raw-dir goes with --reparse")

    raw_files = RawFiles(args.raw_dir, storage.Client()) if args.reparse else None
    register_sources()
    for name in sources:
        totals = replay_source(CONTRACTS[name], raw_files, args.drop_orphans)
        orphans = f"{totals['orphans']} orphans {'dropped' if args.drop_orphans else 'kept (see --drop-orphans)'}"
        print(
            f"{name}: {totals['files']} files, {totals['rows']} rows, {totals['rejected']} rejected, {orphans}, "
            f"{totals['refused']} files left as they were"
        )


if __name__ == "__main__":
    main()
