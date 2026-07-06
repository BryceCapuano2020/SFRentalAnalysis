"""FastAPI app: mounts the DESIGN §8 REST surface under /api. Read-only; the
scraper owns all writes and the post-scrape matview refresh (M1)."""
from __future__ import annotations

from contextlib import asynccontextmanager

import psycopg
import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool

from ..config import settings
from .routes import listings, meta, stats

log = structlog.get_logger(__name__)


def _configure(conn: psycopg.Connection) -> None:
    """Cap per-connection query time so a slow/pathological query can't pin a
    backend; runs once per new pooled connection. Commit exits the implicit
    transaction so the connection returns to the pool clean."""
    conn.execute("SET statement_timeout = '8s'")
    # market()/listings window + percentile sorts benefit from more sort/hash
    # memory than the 4MB default; 16MB/conn is safe at pool max_size=8 (128MB).
    conn.execute("SET work_mem = '16MB'")
    conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Read database_url_api here (not at import) so tests can repoint settings
    # first. Least-privilege: the API is entirely read-only (deploy/db/roles.sql
    # grants sfr_api SELECT-only), so it never needs the writer/migrate DSNs.
    pool = ConnectionPool(
        settings.database_url_api,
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

# Allow-listed origins (settings.cors_origins / CORS_ORIGINS env); in production
# nginx proxies /api same-origin (DESIGN §2), so this mainly guards dev/direct access.
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.exception_handler(psycopg.errors.DataError)
def data_error_handler(request: Request, exc: psycopg.errors.DataError) -> JSONResponse:
    """Query-param bounds (Query ge/le) reject most bad input as a 422 before it
    reaches SQL; this is defense-in-depth for whatever still slips through a
    numeric/text cast (e.g. NumericValueOutOfRange) — a client error, not a 500."""
    log.warning("invalid_query_param", err=str(exc), path=request.url.path)
    return JSONResponse(status_code=400, content={"detail": "invalid query parameter"})


@app.exception_handler(Exception)
def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Last-resort catch-all: log the real error server-side, leak nothing to
    the client."""
    log.error("unhandled_exception", err=str(exc), path=request.url.path)
    return JSONResponse(status_code=500, content={"detail": "internal server error"})


app.include_router(stats.router, prefix="/api/stats", tags=["stats"])
app.include_router(listings.router, prefix="/api", tags=["listings"])
app.include_router(meta.router, prefix="/api/meta", tags=["meta"])
