"""Shared test fixtures. DB fixtures target the compose `db` service and skip
cleanly when it is unreachable (`docker compose up -d db` to enable them)."""
from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from sfrentals import migrate
from sfrentals.config import settings
from sfrentals.geo import neighborhoods

FIXTURES = Path(__file__).parent / "fixtures"
MUTABLE_TABLES = ("price_history", "rejected_listings", "listings", "scrape_runs")


def load(name: str) -> str:
    return (FIXTURES / name).read_text()


@pytest.fixture(scope="session")
def _schema() -> str:
    """Ensure the test DB schema + neighborhood seed exist once per session."""
    dsn = settings.database_url
    try:
        migrate.run(dsn)
        with psycopg.connect(dsn) as conn:
            neighborhoods.seed(conn)
            conn.commit()
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unavailable ({exc}); run `docker compose up -d db`")
    return dsn


@pytest.fixture
def db(_schema) -> psycopg.Connection:
    """A connection with the mutable tables truncated before/after each test."""
    conn = psycopg.connect(_schema)
    conn.execute(f"TRUNCATE {', '.join(MUTABLE_TABLES)} RESTART IDENTITY CASCADE")
    conn.commit()
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()
