import hashlib
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"

# One cleaning step: either a function name (`text`) or a single-key mapping with its arguments (`{date: {...}}`)
CleanStep = str | dict[str, Any]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ValueMap(StrictModel):
    from_column: str
    default: str | None = None
    values: dict[str, str]


class Scd2(StrictModel):
    slot: list[str]
    version_key: str


class Check(StrictModel):
    """A row-level rule. A row that breaks it goes to ops.rejected_rows instead of the table."""

    column: str
    regex: str | None = None
    min: float | None = None
    max: float | None = None
    gte_column: str | None = None

    @model_validator(mode="after")
    def has_a_rule(self) -> "Check":
        if self.regex is None and self.min is None and self.max is None and self.gte_column is None:
            raise ValueError(f"check on {self.column} has no rule")
        return self


class Identity(StrictModel):
    """How to tell which listing a record of silver.call continues (app/core/call_identity.py)."""

    # The source's own id of the call: a column, or a path into the record (`@.reference`). Two different ids are two
    # calls. Leave out what only looks like one: a measure's number or the id of a parent topic
    id: str | None = None
    # Columns that do not change over a call's life; records are compared only where all of them agree
    block: list[str] = []

    @model_validator(mode="after")
    def names_something(self) -> "Identity":
        if self.id is None and not self.block:
            raise ValueError("identity needs an id or a block")
        return self


class TableSpec(StrictModel):
    table: str
    from_path: str = Field(alias="from")
    # A path into the document; the table is built only from documents where it yields a value (a file that
    # carries what the table needs, such as the facet ingest searched by)
    only_if: str | None = None
    # A list is a fallback chain: the first path that yields a value wins
    map: dict[str, str | list[str]]
    key: list[str] = []
    load_mode: Literal["upsert", "snapshot_scoped", "scd2", "insert_if_new"] = "upsert"
    # Observation time of the row. An older file must not overwrite a newer one.
    event_time: str | None = None
    scope: list[str] = []
    scd2: Scd2 | None = None
    identity: Identity | None = None
    constants: dict[str, Any] = {}
    value_maps: dict[str, ValueMap] = {}
    row_hash_exclude: list[str] | None = None
    with_file_id: bool = False
    track_updated_at: bool = False
    insert_only: list[str] = []
    keep_if_null: list[str] = []
    # Cleaning: column -> ordered steps (see app/core/cleaning.py)
    clean: dict[str, list[CleanStep]] = {}
    # Filled from a path when the column is still NULL after cleaning
    # A path, or several tried in order (the first non-empty wins)
    defaults: dict[str, str | list[str]] = {}
    # Columns built from other cleaned columns: {"format": "x:{a}:{b}"} or {"hash": ["a", "b"]}
    derive: dict[str, dict[str, Any]] = {}
    # Columns that only feed `derive`, `defaults` or `checks` and are not part of the table
    scratch: list[str] = []
    required: list[str] = []
    checks: list[Check] = []
    # Share of rejected rows above which the whole file is quarantined
    max_reject_ratio: float = 1.0
    # Keep one row per key inside the file; the last one wins
    dedup_in_file: bool = False


class QualityRule(StrictModel):
    not_null: list[str] | None = None
    regex: dict[str, str] | None = None
    min_rows: dict[str, int] | None = None
    max_drop_ratio: dict[str, float] | None = None


class ParserLayout(StrictModel):
    """A way to read one worksheet. The first layout whose required columns are all present wins."""

    name: str
    # canonical column -> accepted header spellings (compared after lower-casing and collapsing spaces)
    columns: dict[str, list[str]]
    required: list[str]
    constants: dict[str, Any] = {}
    # A row whose value in the column matches the pattern is a summary, not a record
    skip_if: dict[str, str] = {}
    # html tables: a row with fewer filled cells is a group heading; its text goes to `group_column` of the
    # rows that follow
    min_cells: int = 1
    group_column: str | None = None
    # xlsx: the title of the worksheet is stored in this column (one sheet per region, say)
    sheet_column: str | None = None


class HtmlField(StrictModel):
    select: str | None = None
    attr: str | None = None
    # Takes several matches from the selector instead of the first one
    all: bool = False


class HtmlSite(StrictModel):
    """Pages on these hosts are also read by a site's own reader (app/core/parsers/sites/)."""

    parser: str
    # Exact host names, as in the page's URL (www. and the bare domain are two hosts)
    hosts: list[str]

    @model_validator(mode="after")
    def is_known(self) -> "HtmlSite":
        from app.core.parsers.sites import SITE_PARSERS

        if self.parser not in SITE_PARSERS:
            raise ValueError(f"no site reader called {self.parser!r}; known: {', '.join(sorted(SITE_PARSERS))}")
        if any(host != host.lower() or "/" in host for host in self.hosts):
            raise ValueError(f"{self.parser}: hosts are lower-case host names, without a scheme or a path")
        return self


class HtmlPage(StrictModel):
    """A whole page as one record: its title and the readable text of its main content."""

    # Sites whose readers add facts and documents to the record (`site`, `facts`, `documents`)
    sites: list[HtmlSite] = []
    # Candidates for the main content; the one with the most text wins, <body> when none has `min_chars`
    content: list[str] = ["main", "article", "[role=main]", "#content", "#main", ".content", ".main-content"]
    # Removed before reading: page chrome, scripts and consent banners. Not <form>: ASP.NET pages wrap the
    # whole content in one
    drop: list[str] = [
        "script", "style", "noscript", "template", "svg", "iframe", "button", "input", "select", "textarea",
        "nav", "header", "footer", "aside", "[role=navigation]", "[aria-hidden=true]",
        "[class*=cookie]", "[id*=cookie]", "[class*=breadcrumb]", "[class*=share]",
    ]
    min_chars: int = 200
    # Longer text is cut: a page is a description, not a document dump
    max_chars: int = 60000


class DocumentSpec(StrictModel):
    """A PDF or DOCX as one record of its text (app/core/parsers/office.py). Past a limit the file is rejected."""

    max_pages: int = 600
    # Letters per page on average below which a file counts as a scan without a text layer
    min_letters_per_page: int = 40
    max_chars: int = 2_000_000
    # DOCX: the declared size of word/document.xml, checked before it is inflated
    max_xml_bytes: int = 64 * 1024 * 1024


class ParserSpec(StrictModel):
    # xlsx
    layouts: list[ParserLayout] = []
    sheets_exclude: list[str] = []
    header_search_rows: int = 10
    # json / jsonl
    records_path: str | None = None
    # html: each match of `items` is a record, `fields` are read inside it
    items: str | None = None
    fields: dict[str, HtmlField] = {}
    # html tables: CSS selector of the tables to read with `layouts`
    tables: str | None = None
    # html: the whole page is one record (title, text)
    page: HtmlPage | None = None
    # document (PDF, DOCX)
    document: DocumentSpec | None = None
    # csv
    delimiter: str = ","
    encoding: str = "utf-8"


class Contract(StrictModel):
    source: str
    format: Literal["json", "jsonl", "xlsx", "html", "csv", "document"]
    raw_table: str
    raw_mode: Literal["jsonb"]
    # Only for manifest contracts: the whole file is one document with a version field
    accept_manifest_versions: list[int] = []
    parser: ParserSpec = ParserSpec()
    # Raw only: no core step
    passthrough: bool = False
    core: list[TableSpec] = []
    quality: list[QualityRule] = []
    marts: list[str] = []
    path: str = ""
    sha256: str = ""

    @property
    def is_manifest(self) -> bool:
        return bool(self.accept_manifest_versions)

    @model_validator(mode="after")
    def is_consistent(self) -> "Contract":
        if self.passthrough and self.core:
            raise ValueError("a passthrough contract cannot have core tables")
        if not self.passthrough and not self.core:
            raise ValueError("a contract needs core tables or passthrough: true")
        for spec in self.core:
            _check_spec(spec)
        return self


def _check_spec(spec: TableSpec) -> None:
    from app.core.cleaning import validate_steps

    if spec.only_if is not None and not spec.only_if.startswith("$"):
        raise ValueError(f"{spec.table}: only_if is a path into the whole document and starts with $")
    columns = set(spec.map) | set(spec.constants) | set(spec.derive) | set(spec.value_maps)
    for column in [*spec.required, *spec.clean, *spec.defaults, *spec.scratch, *(check.column for check in spec.checks)]:
        if column not in columns:
            raise ValueError(f"{spec.table}: {column} is not a column of the table spec")
    for column, steps in spec.clean.items():
        validate_steps(spec.table, column, steps)
    for column, rule in spec.derive.items():
        validate_steps(spec.table, column, rule.get("then", []))
        when = rule.get("when", {})
        if not isinstance(when, dict):
            raise ValueError(f"{spec.table}: derive {column}: `when` takes {{column: value}}")
        for name in when:
            if name not in columns:
                raise ValueError(f"{spec.table}: derive {column}: when {name} is not a column of the table spec")
    _check_event_time(spec, columns)
    if spec.identity is not None:
        named = [*spec.identity.block, *([spec.identity.id] if spec.identity.id else [])]
        for column in named:
            # A scratch column is gone from the row that is stored, so a stored listing could not be compared by it
            if not column.startswith("@.") and (column not in columns or column in spec.scratch):
                raise ValueError(f"{spec.table}: identity {column} is not a stored column of the table spec")
        if any(column.startswith("@.") for column in spec.identity.block):
            raise ValueError(f"{spec.table}: identity.block takes columns, not paths")


def _check_event_time(spec: TableSpec, columns: set[str]) -> None:
    """upsert, snapshot and SCD2 need a clock; insert_if_new never overwrites, so it has none."""
    if spec.load_mode == "insert_if_new":
        if spec.event_time:
            raise ValueError(f"{spec.table}: insert_if_new does not take event_time")
        return
    if not spec.event_time:
        raise ValueError(f"{spec.table}: {spec.load_mode} needs event_time")
    if spec.event_time not in columns:
        raise ValueError(f"{spec.table}: event_time {spec.event_time!r} is not a column of the table spec")


def load_contracts(directory: Path = CONTRACTS_DIR) -> dict[str, Contract]:
    contracts = {}
    for path in sorted(directory.glob("*.yaml")):
        content = path.read_bytes()
        contract = Contract.model_validate(yaml.safe_load(content))
        if contract.source != path.stem:
            raise ValueError(f"{path.name}: source must match the file name")
        contract.path = f"contracts/{path.name}"
        contract.sha256 = hashlib.sha256(content).hexdigest()
        contracts[contract.source] = contract
    return contracts
