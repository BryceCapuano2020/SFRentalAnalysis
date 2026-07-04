"""Pipeline data structures. Plain dataclasses shared across stages."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class IndexItem:
    """A post id + URL discovered in the search index (DIFF stage input).

    ``price`` is the sapi's current asking price (None when absent), used to
    catch in-place price edits on already-known posts without a detail re-fetch.
    """

    cl_post_id: int
    subarea: str
    url: str
    price: int | None = None


@dataclass
class ParsedListing:
    """Fields extracted from a detail page (PARSE stage output)."""

    cl_post_id: int
    subarea: str
    url: str
    title: str
    body: str | None = None
    price: int | None = None
    beds: int | None = None
    baths: float | None = None
    sqft: int | None = None
    hood_raw: str | None = None
    lat: float | None = None
    lng: float | None = None
    image_count: int = 0
    image_urls: list[str] = field(default_factory=list)
    attrs: dict = field(default_factory=dict)
    posted_at: datetime | None = None
    concessions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Verdict:
    """Scam-gate outcome. decision is 'pass' or 'reject'."""

    decision: str
    stage: str  # 'rule' | 'llm'
    reason_code: str
    confidence: float | None = None
