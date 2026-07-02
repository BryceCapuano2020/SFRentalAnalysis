"""FastAPI app: mounts the DESIGN §8 REST surface under /api. Read-only; the
scraper owns all writes and the post-scrape matview refresh (M1)."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import feeds, listings, meta, stats

app = FastAPI(title="SF Rental Analytics API", version="0.1.0")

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
# Feeds live under /feeds (not /api): renter-facing RSS/JSON syndication.
app.include_router(feeds.router, prefix="/feeds", tags=["feeds"])
