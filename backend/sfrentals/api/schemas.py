"""Response models mirroring the frontend contract (frontend/src/api/types.ts).
Field names/shapes must match exactly — the UI is the source of truth."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

RunStatus = str  # 'running'|'ok'|'degraded'|'blocked'|'error'|'interrupted' (stored verbatim)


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
    # wow_change: WoW change in the median ASKING PRICE OF NEWLY-LISTED units
    # (deduped, gated on n_this_week/n_last_week each) — NOT the WoW change of
    # median_rent above, which is the standing active-inventory median. See
    # queries.neighborhood_stats for why the two quantities differ.
    wow_change: float | None
    n_this_week: int
    n_last_week: int


class VelocityBucket(BaseModel):
    label: str
    count: int


class VelocityResponse(BaseModel):
    median_dom: int | None
    n: int
    distribution: list[VelocityBucket]


class HistogramBucket(BaseModel):
    min: int
    max: int
    count: int


class DistributionResponse(BaseModel):
    n: int  # total priced listings in scope, always present (empty-state honesty)
    buckets: list[HistogramBucket]


class InventoryCount(BaseModel):
    beds: int
    count: int


class InventoryResponse(BaseModel):
    counts: list[InventoryCount]
    median_rent: int | None  # median active rent under the hood/beds filter; null if none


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


class ScamReasonBucket(BaseModel):
    reason_code: str
    count: int


# "Top scam patterns caught" -- content-free (rejected_listings carries no
# listing text, DESIGN §6), so this is safe to publish as-is.
class ScamReasonsResponse(BaseModel):
    reasons: list[ScamReasonBucket]


class GateAccuracyResponse(BaseModel):
    days: int
    m1_escape_rate: float          # scams we accepted that CL later caught
    m1_flagged_after_accept: int
    m1_accepted: int
    m2_wrongful_hide_rate: float   # our hides later proven legit
    m2_proven_legit: int
    m2_hidden_non_flagged: int


class PriceCutPoint(BaseModel):
    day: date
    reposts: int
    price_cuts: int


class PriceCutsResponse(BaseModel):
    events: list[PriceCutPoint]
    avg_cut_pct: float | None  # per-listing whole-lifecycle first->last drop, averaged


class PriceCut(BaseModel):
    """The listing's latest price decrease vs its previous observed price."""
    amount: int    # signed dollars, negative (the drop)
    pct: float     # signed fraction, e.g. -0.04
    since: datetime


class Amenities(BaseModel):
    """Compact renter-facing amenity view over the listing's attrs jsonb.
    laundry/parking/housing_type are normalized enums, null when undisclosed."""
    pets_cat: bool
    pets_dog: bool
    furnished: bool
    no_smoking: bool
    laundry: str | None      # in_unit | hookups | on_site | none
    parking: str | None      # garage | off_street | carport | street | none
    housing_type: str | None  # apartment | condo | house | ... | other


class Listing(BaseModel):
    """Bulk list/archive row. No title/url: this is a paginated feed of the
    whole active+delisted inventory, and republishing scraped CL titles/links
    at that scale is the litigation-risk pattern (3Taps/Radpad) — see
    GeoListing below. ListingDetail (single-item) is the sole surviving
    surface for the original title/link."""
    cl_post_id: int
    price: int | None
    beds: int | None
    baths: float | None
    sqft: int | None
    neighborhood: str | None
    posted_at: datetime | None
    first_seen: datetime
    days_on_market: int | None
    concessions: list[str]
    vs_market: float | None  # price vs neighborhood x beds comp median; null if thin
    comp_count: int | None   # size of that comp bucket (for the tooltip)
    # True when the comp bucket is thin (< COMP_MIN_SAMPLE) or has zero price
    # spread (all comps at one price) — vs_market still computes but the UI
    # should caveat it as low-confidence.
    comps_degenerate: bool = False
    # True when the hood x beds bucket was too thin and vs_market/comp_count
    # fell back to the citywide-by-beds tier (V1 comp fallback ladder) — the
    # UI must label this as a wider, neighborhood-blind read, not a local one.
    vs_market_citywide: bool = False
    price_cut: PriceCut | None  # latest decrease; null when last change was a raise
    repost_count: int        # total listings in this row's repost group (1 = ungrouped)
    group_first_seen: datetime  # earliest first_seen in the group = true time on market
    amenities: Amenities
    # Delisted-archive extras — null on active rows (status=delisted / detail).
    delisted_at: datetime | None = None
    final_price: int | None = None     # == price for delisted rows
    total_cut_pct: float | None = None  # (last-first)/first over price_history; null if <2 obs


class ListingsResponse(BaseModel):
    data: list[Listing]
    page: int
    total: int


class GeoListing(BaseModel):
    """Compact map marker — active, geo-coded listings only. No title/url: this
    is a bulk feed of the whole inventory, and republishing scraped CL titles
    in bulk is the litigation-risk pattern (3Taps/Radpad); the detail page
    (/listing/:id) is the sole surviving surface for the original title."""
    cl_post_id: int
    lat: float
    lng: float
    price: int | None
    beds: int | None


class LastRun(BaseModel):
    id: int
    started_at: datetime
    finished_at: datetime | None
    status: RunStatus
    pages_fetched: int
    new_count: int
    delisted_count: int
    rejected_rule: int      # ingest-time rule-stage hard rejects, this run
    rejected_regate: int    # sweep re-review hides of previously-passed listings
    rejected_llm: int
    parse_errors: int
    llm_failopen: int
    error: str | None
    stale: bool  # True when the reference timestamp is older than 2x the scrape interval
    matviews_refreshed: bool | None  # None = not attempted this run; else the refresh outcome
    snapshot_stale: bool  # True when the latest run's post-write matview refresh failed
    scrape_interval_hours: int  # configured cadence (settings.scrape_interval_hours), not per-run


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


# --- market overview -------------------------------------------------------

class MarketBedsBucket(BaseModel):
    beds: int            # 5 = the "5+" bucket
    label: str           # "0" | "1" | "2" | "3" | "4" | "5+"
    count: int
    p10: int
    p25: int
    median: int
    p75: int
    p90: int


class MarketSupplyPoint(BaseModel):
    day: date
    new_count: int
    delisted_count: int


class MarketCuts(BaseModel):
    share_with_cut: float          # active listings whose latest change was a cut
    median_cut_pct: float | None   # signed fraction, e.g. -0.05


class MarketAmenity(BaseModel):
    key: str
    share: float                       # active-listing share carrying the amenity
    median_price: int | None           # beds-standardized, WITH the amenity
    median_price_without: int | None   # beds-standardized, WITHOUT it


class MarketCoverage(BaseModel):
    active_total: int
    laundry: float        # share of active listings disclosing each field
    parking: float
    housing_type: float


class MarketResponse(BaseModel):
    by_beds: list[MarketBedsBucket]
    supply: list[MarketSupplyPoint]
    cuts: MarketCuts
    amenities: list[MarketAmenity]
    reposted_share: float
    coverage: MarketCoverage


# --- listing detail --------------------------------------------------------

class PriceTimelinePoint(BaseModel):
    price: int
    observed_at: datetime


class ListingComps(BaseModel):
    """Market context over ACTIVE neighborhood x beds comps. Stats null below
    COMP_MIN_SAMPLE; n is always present so the UI can show sample honesty.

    V1 comp fallback ladder: when the hood x beds bucket is too thin,
    is_citywide=True marks a citywide-by-beds fallback read instead (n/median
    describe that wider bucket; p25/p75/percentile stay null — no meaningful
    per-listing rank at that scope, so the UI shows a vs-median comparison,
    not the IQR band). median is None (degenerate=True) only when even the
    citywide bucket is too thin — the honest "not enough comps at all" case."""
    n: int
    median: int | None
    p25: int | None
    p75: int | None
    percentile: float | None  # this listing's price rank in the bucket [0,1]; null if thin
    # True when thin (n < COMP_MIN_SAMPLE) or zero price spread (min == max
    # comp price) — median/percentile are low-confidence in either case.
    degenerate: bool = False
    is_citywide: bool = False  # n/median describe the citywide-by-beds tier, not the hood


class RepostMember(BaseModel):
    cl_post_id: int
    title: str
    price: int | None
    first_seen: datetime
    delisted_at: datetime | None
    is_self: bool


class RepostGroup(BaseModel):
    group_id: str            # repost_group_id (uuid)
    total_listings: int      # active + delisted members
    group_first_seen: datetime  # min LEAST(posted_at, first_seen) = true market start
    members: list[RepostMember]  # ordered by first_seen


class Lifecycle(BaseModel):
    posted_at: datetime | None
    first_seen: datetime
    last_seen: datetime
    delisted_at: datetime | None
    days_on_market: int | None       # group-aware, per the listings-query convention
    status: Literal["active", "delisted"]


class PostMortem(BaseModel):
    """Delisted-only outcome summary (null while active)."""
    final_price: int | None
    initial_price: int | None        # first price_history observation
    total_cut_pct: float | None      # (final-initial)/initial; null if no net cut
    days_tracked: int                # whole days first_seen → delisted_at


class ListingDetail(Listing):
    """Single-listing view: adds title/url back on top of the bulk Listing
    shape. Per-listing detail (one fetch, one attributed CL post) isn't the
    bulk-redistribution pattern the list feed avoids."""
    title: str
    url: str


class ListingDetailResponse(BaseModel):
    listing: ListingDetail
    price_timeline: list[PriceTimelinePoint]  # ascending
    comps: ListingComps
    repost_group: RepostGroup | None          # null when ungrouped
    lifecycle: Lifecycle
    post_mortem: PostMortem | None            # null while active


# --- negotiation dashboard (A2) --------------------------------------------

class DelistByBeds(BaseModel):
    beds: int
    median_days: float | None
    n: int


class DelistByHood(BaseModel):
    neighborhood_id: int
    name: str
    median_days: float | None
    n: int


class TimeToDelist(BaseModel):
    by_beds: list[DelistByBeds]
    by_hood: list[DelistByHood]


class FirstCut(BaseModel):
    median_days: float | None
    n: int


class CutDepthBucket(BaseModel):
    min: float           # magnitude fraction, e.g. 0.05 = 5%
    max: float
    count: int


class BiggestCut(BaseModel):
    cl_post_id: int
    title: str
    price: int | None
    initial_price: int | None
    cut_pct: float | None  # net (final-initial)/initial, negative
    neighborhood: str | None
    days_on_market: int | None


class NegotiationResponse(BaseModel):
    time_to_delist: TimeToDelist
    days_to_first_cut: FirstCut
    cut_depth: list[CutDepthBucket]
    biggest_active_cuts: list[BiggestCut]
