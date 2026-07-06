"""Minimal forward-only SQL migration runner.

Applies backend/sfrentals/migrations/*.sql in filename order, once each,
tracked in a schema_migrations table. Chosen over Alembic: DDL here is plain
SQL with no autogenerate/branching needs, so a ~30-line runner is simpler and
dependency-free (DESIGN §3 named Alembic; deviation noted in commit).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import psycopg

from .config import settings

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_MATVIEW_RE = re.compile(r"materialized\s+view", re.IGNORECASE)

# Matview-ownership fixup only -- NOT the full deploy/db/roles.sql. That script
# also resets sfr_api/sfr_writer/sfr_migrate passwords to their -v args (or the
# dev fallback when unset), which would silently weaken prod credentials if
# blindly re-run. This is the minimal, safe subset; keep in sync with
# roles.sql's "Materialized views" section if a matview is added/removed.
_MATVIEW_OWNERSHIP_SQL = (
    "ALTER MATERIALIZED VIEW mv_neighborhood_stats OWNER TO sfr_writer;\n"
    "GRANT sfr_writer TO sfr_migrate;"
)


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


def matview_migrations(versions: list[str]) -> list[str]:
    """Which of `versions` (migration filename stems) touch a materialized
    view. CREATE MATERIALIZED VIEW always sets owner = current user, so any
    DROP+CREATE migration run as sfr_migrate silently resets ownership away
    from sfr_writer (deploy/db/roles.sql's "Materialized views" section) --
    the next REFRESH then fails under sfr_writer until roles.sql is
    re-applied. Caller uses this to warn or auto-fix (see runner.py)."""
    return [
        v for v in versions
        if (MIGRATIONS_DIR / f"{v}.sql").exists()
        and _MATVIEW_RE.search((MIGRATIONS_DIR / f"{v}.sql").read_text())
    ]


def reapply_matview_ownership(dsn: str) -> None:
    """Re-run just the matview-ownership fix from roles.sql. Needs a
    superuser DSN: ALTER ... OWNER TO requires the new owner (sfr_writer) to
    hold CREATE on the schema, which it deliberately doesn't -- so this fails
    under sfr_migrate too, even though sfr_migrate is a member of sfr_writer
    (see roles.sql for the full explanation)."""
    with psycopg.connect(dsn) as conn:
        conn.execute(_MATVIEW_OWNERSHIP_SQL)
        conn.commit()


if __name__ == "__main__":
    applied = run()
    print(f"applied: {applied}" if applied else "up to date", file=sys.stderr)
