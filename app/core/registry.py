from sqlalchemy import text

from app.core.contracts import load_contracts
from app.db.session import engine

CONTRACTS = load_contracts()


def register_sources() -> None:
    with engine.begin() as conn:
        for contract in CONTRACTS.values():
            conn.execute(
                text(
                    """
                    INSERT INTO ops.sources (name, contract_path, contract_sha256, raw_table, passthrough)
                    VALUES (:name, :path, :sha256, :raw_table, :passthrough)
                    ON CONFLICT (name) DO UPDATE SET
                        contract_path = EXCLUDED.contract_path,
                        contract_sha256 = EXCLUDED.contract_sha256,
                        raw_table = EXCLUDED.raw_table,
                        passthrough = EXCLUDED.passthrough,
                        registered_at = now()
                    WHERE ops.sources.contract_sha256 IS DISTINCT FROM EXCLUDED.contract_sha256
                    """
                ),
                {
                    "name": contract.source,
                    "path": contract.path,
                    "sha256": contract.sha256,
                    "raw_table": contract.raw_table,
                    "passthrough": contract.passthrough,
                },
            )
