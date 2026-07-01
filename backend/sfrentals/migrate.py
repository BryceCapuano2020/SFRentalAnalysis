"""Minimal forward-only SQL migration runner.

Applies backend/sfrentals/migrations/*.sql in filename order, once each,
tracked in a schema_migrations table. Chosen over Alembic: DDL here is plain
SQL with no autogenerate/branching needs, so a ~30-line runner is simpler and
dependency-free (DESIGN §3 named Alembic; deviation noted in commit).
"""
from __future__ import annotations

import sys
from pathlib import Path

import psycopg

from .config import settings

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _applied(conn: psycopg.Connection) -> set[str]:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    return {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}


def run(dsn: str | None = None) -> list[str]:
    """Apply pending migrations. Returns the versions applied this run."""
    applied_now: list[str] = []
    with psycopg.connect(dsn or settings.database_url) as conn:
        done = _applied(conn)
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = path.stem
            if version in done:
                continue
            conn.execute(path.read_text())
            conn.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s)", (version,)
            )
            conn.commit()
            applied_now.append(version)
    return applied_now


if __name__ == "__main__":
    applied = run()
    print(f"applied: {applied}" if applied else "up to date", file=sys.stderr)
