from pathlib import Path

from sqlalchemy import text

from app.db.session import engine

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "sql" / "migrations"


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


if __name__ == "__main__":
    main()
