"""Request-scoped DB connection. Read-only API → a fresh psycopg connection per
request is sufficient (no writes, no pool needed at single-user volume)."""
from __future__ import annotations

from typing import Iterator

import psycopg

from ..config import settings


def get_conn() -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(settings.database_url)
    try:
        yield conn
    finally:
        conn.close()
