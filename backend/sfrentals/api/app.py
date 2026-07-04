"""FastAPI app: mounts the DESIGN §8 REST surface under /api. Read-only; the
scraper owns all writes and the post-scrape matview refresh (M1)."""
from __future__ import annotations

from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from psycopg_pool import ConnectionPool

from ..config import settings
from .routes import listings, meta, stats


def _configure(conn: psycopg.Connection) -> None:
    """Cap per-connection query time so a slow/pathological query can't pin a
    backend; runs once per new pooled connection. Commit exits the implicit
    transaction so the connection returns to the pool clean."""
    conn.execute("SET statement_timeout = '8s'")
    conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Read database_url here (not at import) so tests can repoint settings first.
    pool = ConnectionPool(
        settings.database_url,
        min_size=2,
        max_size=8,
        open=False,
        configure=_configure,
    )
    pool.open()
    app.state.pool = pool
    try:
        yield
    finally:
        pool.close()


app = FastAPI(
    title="SF Rental Analytics API",
    version="0.1.0",
    lifespan=lifespan,
    # Docs/OpenAPI schema off by default (prod-safe); enable via API_DOCS=1 (dev).
    docs_url="/docs" if settings.api_docs_enabled else None,
    redoc_url="/redoc" if settings.api_docs_enabled else None,
    openapi_url="/openapi.json" if settings.api_docs_enabled else None,
)

# Dev-friendly CORS; in production nginx proxies /api same-origin (DESIGN §2).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(stats.router, prefix="/api/stats", tags=["stats"])
app.include_router(listings.router, prefix="/api", tags=["listings"])
app.include_router(meta.router, prefix="/api/meta", tags=["meta"])
