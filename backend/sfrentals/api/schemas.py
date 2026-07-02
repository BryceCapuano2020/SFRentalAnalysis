"""Response models mirroring the frontend contract (frontend/src/api/types.ts).
Field names/shapes must match exactly — the UI is the source of truth."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel

RunStatus = str  # 'running' | 'ok' | 'blocked' | 'error' (stored verbatim)


class TrendPoint(BaseModel):
    day: date
    p25: int
    median: int
    p75: int
    n: int


class TrendSeries(BaseModel):
    beds: int
    points: list[TrendPoint]


class TrendsResponse(BaseModel):
    series: list[TrendSeries]


class NeighborhoodStat(BaseModel):
    neighborhood_id: int
    name: str
    median_rent: int | None
    median_ppsf: float | None
    inventory: int
    wow_change: float | None


class VelocityBucket(BaseModel):
    label: str
    count: int


class VelocityResponse(BaseModel):
    median_dom: int | None
    distribution: list[VelocityBucket]


class HistogramBucket(BaseModel):
    min: int
    max: int
    count: int


class DistributionResponse(BaseModel):
    buckets: list[HistogramBucket]


class InventoryCount(BaseModel):
    beds: int
    count: int


class InventoryResponse(BaseModel):
    counts: list[InventoryCount]


class BudgetNeighborhood(BaseModel):
    neighborhood_id: int
    name: str
    affordable: int
    total: int
    pct: float


class BudgetResponse(BaseModel):
    max_price: int
    beds: int | None
    total_active: int
    affordable: int
    affordable_pct: float
    neighborhoods: list[BudgetNeighborhood]
    beds_mix: list[InventoryCount]
    median_sqft_affordable: int | None
    median_sqft_overall: int | None


class ScamRatePoint(BaseModel):
    day: date
    rejected_rule: int
    rejected_llm: int
    accepted: int
    scam_rate: float


class ScamRateResponse(BaseModel):
    points: list[ScamRatePoint]
    overall_rate: float


class PriceCutPoint(BaseModel):
    day: date
    reposts: int
    price_cuts: int


class PriceCutsResponse(BaseModel):
    events: list[PriceCutPoint]
    avg_cut_pct: float | None


class PriceCut(BaseModel):
    """The listing's latest price decrease vs its previous observed price."""
    amount: int    # signed dollars, negative (the drop)
    pct: float     # signed fraction, e.g. -0.04
    since: datetime


class Listing(BaseModel):
    cl_post_id: int
    title: str
    price: int | None
    beds: int | None
    baths: float | None
    sqft: int | None
    neighborhood: str | None
    posted_at: datetime | None
    first_seen: datetime
    days_on_market: int | None
    url: str
    concessions: list[str]
    vs_market: float | None  # price vs neighborhood x beds comp median; null if thin
    comp_count: int | None   # size of that comp bucket (for the tooltip)
    price_cut: PriceCut | None  # latest decrease; null when last change was a raise
    repost_count: int        # total listings in this row's repost group (1 = ungrouped)
    group_first_seen: datetime  # earliest first_seen in the group = true time on market


class ListingsResponse(BaseModel):
    data: list[Listing]
    page: int
    total: int


class GeoListing(BaseModel):
    """Compact map marker — active, geo-coded listings only."""
    cl_post_id: int
    lat: float
    lng: float
    price: int | None
    beds: int | None
    title: str
    url: str


class LastRun(BaseModel):
    id: int
    started_at: datetime
    finished_at: datetime | None
    status: RunStatus
    pages_fetched: int
    new_count: int
    delisted_count: int
    rejected_rule: int
    rejected_llm: int
    parse_errors: int
    error: str | None


class ConcessionNeighborhood(BaseModel):
    neighborhood_id: int
    name: str
    total: int
    with_concession: int
    rate: float


class ConcessionStatsResponse(BaseModel):
    overall_rate: float
    total: int
    with_concession: int
    neighborhoods: list[ConcessionNeighborhood]


class Neighborhood(BaseModel):
    id: int
    name: str
