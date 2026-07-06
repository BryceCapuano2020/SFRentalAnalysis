"""Shared test fixtures.

DB fixtures run against a DEDICATED `sfrentals_test` database on the compose
`db` server — never the app data. The test DSN is derived by rewriting the
dbname in `settings.database_url` to `<dbname>_test` (or `TEST_DATABASE_URL` if
set); the database is created on first use, migrated + seeded, and `settings`
is repointed at it for the session so the API and every helper hit the test DB.
Fixtures skip cleanly when the server is unreachable (`docker compose up -d db`).
"""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import pytest

from sfrentals import migrate, persist
from sfrentals.config import settings
from sfrentals.geo import neighborhoods

FIXTURES = Path(__file__).parent / "fixtures"
MUTABLE_TABLES = ("price_history", "rejected_listings", "listings", "scrape_runs")


def load(name: str) -> str:
    return (FIXTURES / name).read_text()


def _dbname(dsn: str) -> str:
    return conninfo_to_dict(dsn).get("dbname", "")


def _test_dsn() -> str:
    """Resolve the isolated test DSN: TEST_DATABASE_URL, else app DSN with the
    dbname suffixed `_test`."""
    if override := os.environ.get("TEST_DATABASE_URL"):
        return override
    params = conninfo_to_dict(settings.database_url)
    params["dbname"] = f"{params.get('dbname', 'sfrentals')}_test"
    return make_conninfo(**params)


def _ensure_database(dsn: str) -> None:
    """Create the test database if absent. Connects to the server's default
    `postgres` db (CREATE DATABASE cannot run inside a transaction, hence
    autocommit). PostGIS is installed per-db by migration 0001's
    CREATE EXTENSION, so nothing extra is needed here."""
    name = _dbname(dsn)
    admin = make_conninfo(**{**conninfo_to_dict(dsn), "dbname": "postgres"})
    with psycopg.connect(admin, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (name,)
        ).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def _schema() -> str:
    """Provision the test DB (create + migrate + seed) once per session and
    repoint `settings.database_url` at it so the API and helpers use it too."""
    dsn = _test_dsn()
    if not _dbname(dsn).endswith("_test"):
        raise RuntimeError(f"Refusing tests: test DSN dbname must end '_test': {dsn!r}")
    try:
        _ensure_database(dsn)
        migrate.run(dsn)
        with psycopg.connect(dsn) as conn:
            neighborhoods.seed(conn)
            conn.commit()
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unavailable ({exc}); run `docker compose up -d db`")
    # frozen dataclass singleton; mutate in place so all importers see the test
    # DB. Repoint the per-role DSNs too (app.py reads database_url_api) --
    # tests exercise one shared (superuser-equivalent) test role across all
    # paths rather than provisioning sfr_api/sfr_writer/sfr_migrate per suite.
    object.__setattr__(settings, "database_url", dsn)
    object.__setattr__(settings, "database_url_api", dsn)
    object.__setattr__(settings, "database_url_writer", dsn)
    object.__setattr__(settings, "database_url_migrate", dsn)
    return dsn


@pytest.fixture(scope="session")
def _api_pool(_schema):
    """Open the app's connection pool for the session. The module-level
    `TestClient(app)` in the API tests doesn't run the lifespan unless it's
    context-managed, so enter it once here (after `_schema` repoints settings at
    the test DB) to populate `app.state.pool` for request handling."""
    from fastapi.testclient import TestClient

    from sfrentals.api.app import app

    with TestClient(app):
        yield


@pytest.fixture
def db(_schema, _api_pool) -> psycopg.Connection:
    """A connection with the mutable tables truncated, and the derived matviews
    reset to match, before each test.

    The matviews (mv_price_trends, mv_neighborhood_stats) are
    read-only projections of the mutable tables but aren't touched by TRUNCATE,
    so a prior test's REFRESH can otherwise leak stale rows into a later test
    that reads a matview without refreshing it itself. Committing the truncate
    first, separately from the refresh, keeps refresh_matviews' internal
    first-run rollback (see persist.py) from ever undoing the truncate.

    Hard-fails (never skips) if the DSN's dbname is not `*_test`, so a
    misconfiguration can never truncate app data."""
    if not _dbname(_schema).endswith("_test"):
        raise RuntimeError(f"Refusing to TRUNCATE non-test database: {_schema!r}")
    conn = psycopg.connect(_schema)
    conn.execute(f"TRUNCATE {', '.join(MUTABLE_TABLES)} RESTART IDENTITY CASCADE")
    conn.commit()
    persist.refresh_matviews(conn)
    conn.commit()
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()
