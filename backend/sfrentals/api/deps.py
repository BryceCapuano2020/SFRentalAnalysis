"""Request-scoped DB connection drawn from the app's psycopg pool (opened in
the FastAPI lifespan). Read-only API; the pool caps connection count and applies
a per-connection statement_timeout to bound blast radius on the VPS."""
from __future__ import annotations

from typing import Iterator

import psycopg
from fastapi import Request


def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    with request.app.state.pool.connection() as conn:
        yield conn
