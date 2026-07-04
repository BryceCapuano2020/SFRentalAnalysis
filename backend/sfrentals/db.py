"""Thin psycopg3 connection helper. Scraper is single-threaded → no pool needed."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg

from .config import settings


@contextmanager
def connect(dsn: str | None = None, *,
           autocommit: bool = False) -> Iterator[psycopg.Connection]:
    """Yield a connection.

    Default mode is transactional: commits on success, rolls back on error.
    ``autocommit=True`` commits each statement immediately instead — use it for
    read-only work interleaved with slow network I/O (index/detail fetches, the
    LLM gate), so no transaction ever sits open across a network call."""
    conn = psycopg.connect(dsn or settings.database_url, autocommit=autocommit)
    try:
        yield conn
        if not autocommit:
            conn.commit()
    except Exception:
        if not autocommit:
            conn.rollback()
        raise
    finally:
        conn.close()
