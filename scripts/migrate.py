import hashlib
from pathlib import Path

from sqlalchemy import text

from app.db.session import engine

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "sql" / "migrations"
MARTS_DIR = ROOT / "sql" / "marts"


def main() -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS ops")
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS ops.schema_migrations ("
            "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        applied = set(conn.execute(text("SELECT name FROM ops.schema_migrations")).scalars())
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in applied:
                continue
            conn.exec_driver_sql(path.read_text())
            conn.execute(text("INSERT INTO ops.schema_migrations (name) VALUES (:name)"), {"name": path.name})
            print(f"Applied {path.name}")

        # A mart is a view, so it is rebuilt whenever its file changes; the hash in the name tells which version is live
        for path in sorted(MARTS_DIR.glob("*.sql")):
            content = path.read_text()
            name = f"marts/{path.name}@{hashlib.sha256(content.encode()).hexdigest()[:12]}"
            if name in applied:
                continue
            conn.exec_driver_sql(content)
            conn.execute(text("INSERT INTO ops.schema_migrations (name) VALUES (:name)"), {"name": name})
            print(f"Applied {name}")


if __name__ == "__main__":
    main()
