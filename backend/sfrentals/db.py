"""Thin psycopg3 connection helper. Scraper is single-threaded → no pool needed."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg

from .config import settings


@contextmanager
def connect(dsn: str | None = None) -> Iterator[psycopg.Connection]:
    """Yield a connection, committing on success and rolling back on error."""
    conn = psycopg.connect(dsn or settings.database_url)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
