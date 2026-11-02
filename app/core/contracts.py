import hashlib
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ValueMap(StrictModel):
    from_column: str
    default: str | None = None
    values: dict[str, str]


class Scd2(StrictModel):
    slot: list[str]
    version_key: str


class TableSpec(StrictModel):
    table: str
    from_path: str = Field(alias="from")
    map: dict[str, str]
    key: list[str] = []
    load_mode: Literal["upsert", "snapshot_scoped", "scd2", "insert_if_new"] = "upsert"
    scope: list[str] = []
    scd2: Scd2 | None = None
    constants: dict[str, Any] = {}
    value_maps: dict[str, ValueMap] = {}
    row_hash_exclude: list[str] | None = None
    with_file_id: bool = False
    track_updated_at: bool = False
    insert_only: list[str] = []
    keep_if_null: list[str] = []


class QualityRule(StrictModel):
    not_null: list[str] | None = None
    regex: dict[str, str] | None = None
    min_rows: dict[str, int] | None = None
    max_drop_ratio: dict[str, float] | None = None


class Contract(StrictModel):
    source: str
    format: Literal["json"]
    raw_table: str
    raw_mode: Literal["jsonb"]
    accept_manifest_versions: list[int]
    core: list[TableSpec]
    quality: list[QualityRule] = []
    marts: list[str] = []
    path: str = ""
    sha256: str = ""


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
