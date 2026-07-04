// API contract types — mirror DESIGN.md §8. Response shapes beyond the doc's
// column sketches are documented assumptions (see api/client.ts header).

import type { Feature, FeatureCollection, Geometry } from 'geojson';

export type RunStatus = 'running' | 'ok' | 'degraded' | 'blocked' | 'error';

export interface Neighborhood {
  id: number;
  name: string;
}

export interface LastRun {
  id: number;
  started_at: string;
  finished_at: string | null;
  status: RunStatus;
  pages_fetched: number;
  new_count: number;
  delisted_count: number;
  rejected_rule: number;
  rejected_llm: number;
  parse_errors: number;
  llm_failopen: number;
  error: string | null;
  stale?: boolean; // last run older than 2x the scrape interval — dead scraper
}

export interface TrendPoint {
  day: string; // ISO date
  p25: number;
  median: number;
  p75: number;
  n: number;
}

export interface TrendSeries {
  beds: number; // 0 = studio
  points: TrendPoint[];
}

export interface TrendsResponse {
  series: TrendSeries[];
}

export interface NeighborhoodStat {
  neighborhood_id: number;
  name: string;
  median_rent: number | null;
  median_ppsf: number | null;
  inventory: number;
  wow_change: number | null; // fraction, e.g. 0.03 = +3%
}

export type NeighborhoodStatsResponse = NeighborhoodStat[];

export interface VelocityBucket {
  label: string; // e.g. "0-7d"
  count: number;
}

export interface VelocityResponse {
  median_dom: number | null;
  distribution: VelocityBucket[];
  n?: number; // sample size backing median_dom
}

export interface HistogramBucket {
  min: number;
  max: number;
  count: number;
}

export interface DistributionResponse {
  buckets: HistogramBucket[];
  n?: number; // total listings backing the histogram
}

export interface InventoryCount {
  beds: number;
  count: number;
}

export interface InventoryResponse {
  counts: InventoryCount[];
  median_rent: number | null; // true median of active prices under hood/beds filter
}

export interface BudgetNeighborhood {
  neighborhood_id: number;
  name: string;
  affordable: number;
  total: number;
  pct: number; // affordable / total, 0..1
}

export interface BudgetResponse {
  max_price: number;
  beds: number | null;
  total_active: number;
  affordable: number;
  affordable_pct: number; // affordable / total_active, 0..1
  neighborhoods: BudgetNeighborhood[];
  beds_mix: InventoryCount[]; // beds distribution under budget
  median_sqft_affordable: number | null;
  median_sqft_overall: number | null;
}

export interface PriceCutPoint {
  day: string;
  reposts: number;
  price_cuts: number;
}

export interface PriceCutsResponse {
  events: PriceCutPoint[];
  avg_cut_pct: number | null;
}

export interface ScamRatePoint {
  day: string;
  rejected_rule: number;
  rejected_llm: number;
  accepted: number;
  scam_rate: number; // rejected / (rejected + accepted)
}

export interface ScamRateResponse {
  points: ScamRatePoint[];
  overall_rate: number;
}

// Gate-accuracy (§6 persistence tradeoff): M1 escape rate is a scam we accepted
// that Craigslist later caught (retro-hidden as cl_flagged); M2 wrongful-hide
// rate is one of our own hides later proven legit (delisted organically or
// still live 30d+ after the hide, per the hidden-recheck pass).
export interface GateAccuracyResponse {
  days: number;
  m1_escape_rate: number;
  m1_flagged_after_accept: number;
  m1_accepted: number;
  m2_wrongful_hide_rate: number;
  m2_proven_legit: number;
  m2_hidden_non_flagged: number;
}

// Latest price decrease vs the listing's previous observed price. Null when the
// last change was a raise / no change — a motivated-landlord signal.
export interface PriceCut {
  amount: number; // signed dollars, negative (the drop), e.g. -150
  pct: number; // signed fraction, e.g. -0.04
  since: string; // ISO datetime of the cut
}

// Compact renter-facing amenity view over the listing's attrs. laundry/parking/
// housing_type are normalized enums, null when the source listing didn't disclose
// them (they populate as inventory churns — no historical backfill).
export interface Amenities {
  pets_cat: boolean;
  pets_dog: boolean;
  furnished: boolean;
  no_smoking: boolean;
  laundry: string | null; // in_unit | hookups | on_site | none
  parking: string | null; // garage | off_street | carport | street | none
  housing_type: string | null; // apartment | condo | house | ... | other
}

export interface Listing {
  cl_post_id: number;
  title: string;
  price: number | null;
  beds: number | null;
  baths: number | null;
  sqft: number | null;
  neighborhood: string | null;
  posted_at: string | null;
  first_seen: string;
  days_on_market: number | null;
  url: string;
  concessions: string[]; // canonical labels, e.g. ['month_free','no_deposit']
  vs_market: number | null; // price vs hood×beds comp median; -0.12 = 12% below
  comp_count: number | null; // size of that comp bucket (null when no comps)
  comps_degenerate?: boolean; // comp bucket too thin/uniform to trust vs_market
  price_cut: PriceCut | null; // latest decrease; null when last change was a raise
  repost_count: number; // total listings in this row's repost group (1 = ungrouped)
  group_first_seen: string; // earliest first_seen in the group = true time on market
  amenities: Amenities;
  leverage_tier: LeverageTier | null; // negotiation-leverage bucket; null = insufficient data
  delisted_at: string | null; // ISO datetime the listing left the market; null = active
  final_price: number | null; // last observed price before delisting
  total_cut_pct: number | null; // signed cumulative cut over the tracked life, clamped <= 0
}

export type LeverageTier = 'strong' | 'moderate' | 'limited';

// --- market overview (GET /api/stats/market) -------------------------------
// Renter "market at a glance": price percentiles by size, 14-day supply flow,
// deal/flag prevalence, and beds-standardized amenity price gaps. Coverage
// fields grow over time (laundry/parking/housing_type have no backfill), so
// shares must be read against their disclosure coverage.

export interface MarketBedsBucket {
  beds: number; // 3 = the "3+" bucket
  label: string; // "0" | "1" | "2" | "3+"
  count: number;
  p10: number;
  p25: number;
  median: number;
  p75: number;
  p90: number;
}

export interface MarketSupplyPoint {
  day: string; // ISO date
  new_count: number;
  delisted_count: number;
}

export interface MarketCuts {
  share_with_cut: number; // active listings whose latest change was a cut, 0..1
  median_cut_pct: number | null; // signed fraction, e.g. -0.05
}

export interface MarketAmenity {
  key: string; // pets_any | cat | dog | laundry_in_unit | parking | furnished | no_smoking
  share: number; // active-listing share carrying the amenity, 0..1
  median_price: number | null; // beds-standardized, WITH the amenity
  median_price_without: number | null; // beds-standardized, WITHOUT it
}

export interface MarketCoverage {
  active_total: number;
  laundry: number; // share of active listings disclosing each field, 0..1
  parking: number;
  housing_type: number;
}

export interface MarketResponse {
  by_beds: MarketBedsBucket[];
  supply: MarketSupplyPoint[];
  cuts: MarketCuts;
  amenities: MarketAmenity[];
  reposted_share: number;
  coverage: MarketCoverage;
}

export interface Paginated<T> {
  data: T[];
  page: number;
  total: number;
}

// Compact active + geo-coded listing for the map markers.
export interface GeoListing {
  cl_post_id: number;
  lat: number;
  lng: number;
  price: number | null;
  beds: number | null;
  title: string;
  url: string;
}

export interface GeoFilter {
  beds?: number;
  min_price?: number;
  max_price?: number;
}

// Neighborhood choropleth: GeoJSON FeatureCollection with rent/inventory props.
export interface HoodProps {
  id: number;
  name: string;
  median_rent: number | null;
  inventory: number;
}

export type HoodFeature = Feature<Geometry, HoodProps>;
export type HoodCollection = FeatureCollection<Geometry, HoodProps>;

// Query param shapes
export type Window = '30d' | '90d' | '180d' | '365d';

export interface StatsFilter {
  hood?: number; // neighborhood id; omit = all
  beds?: number; // omit = all
  window?: Window;
}

export type ListingSort =
  | 'price'
  | '-price'
  | 'beds'
  | '-beds'
  | 'sqft'
  | '-sqft'
  | 'posted'
  | '-posted'
  | 'dom'
  | '-dom'
  | 'vs_market'
  | '-vs_market'
  | 'price_cut'
  | '-price_cut'
  | 'lev'; // negotiation leverage, strong-first (no descending variant)

export interface ListingsFilter {
  hood?: number;
  beds?: number;
  min_price?: number;
  max_price?: number;
  min_sqft?: number;
  // Visibility knob, mirrors the backend default-deny contract: omitted/'active'
  // → live rows only, 'delisted' → archive, 'all' → both.
  status?: 'active' | 'delisted' | 'all';
  has_concession?: boolean;
  has_price_cut?: boolean; // only listings whose latest price change was a cut
  value?: 'good'; // vs_market <= -0.10
  first_seen_hours?: number; // only listings first seen within this window
  min_dom?: number; // active listings on-market >= N days (stale = negotiable)
  reposted?: boolean; // only rows in a repost group of >= 2 (problem unit / bait)
  pets?: 'cat' | 'dog' | 'any'; // pets_cat / pets_dog / either
  laundry_in_unit?: boolean; // laundry === 'in_unit'
  parking?: boolean; // parking in garage|off_street|carport (non-street/none)
  housing_type?: HousingType;
  sort?: ListingSort;
  page?: number;
}

export type HousingType =
  | 'apartment'
  | 'condo'
  | 'house'
  | 'townhouse'
  | 'duplex'
  | 'loft'
  | 'flat'
  | 'other';

export interface BudgetFilter {
  max_price: number;
  beds?: number;
}

// --- negotiation leverage (browser surfacing) -----------------------------
// Per-listing leverage tier scored server-side from stale DOM, price cuts,
// reposts, and vs-market. Merged (declaration merging) onto Listing/ListingsFilter
// to keep the additions self-contained. null tier = insufficient data to score.
// (LeverageTier itself is declared with the listing-detail types above.)
export interface Listing {
  leverage_tier: LeverageTier | null;
}

export interface ListingsFilter {
  // strong → strong only; moderate → strong+moderate.
  leverage?: 'strong' | 'moderate';
}

export interface ApiClient {
  trends(f: StatsFilter): Promise<TrendsResponse>;
  neighborhoodStats(): Promise<NeighborhoodStatsResponse>;
  velocity(f: StatsFilter): Promise<VelocityResponse>;
  distribution(f: StatsFilter): Promise<DistributionResponse>;
  inventory(f: Pick<StatsFilter, 'hood' | 'beds'>): Promise<InventoryResponse>;
  market(): Promise<MarketResponse>;
  budget(f: BudgetFilter): Promise<BudgetResponse>;
  priceCuts(f: Pick<StatsFilter, 'window'>): Promise<PriceCutsResponse>;
  scamRate(f: Pick<StatsFilter, 'window'>): Promise<ScamRateResponse>;
  gateAccuracy(): Promise<GateAccuracyResponse>;
  listings(f: ListingsFilter): Promise<Paginated<Listing>>;
  listingDetail(id: number): Promise<ListingDetail>;
  listingsGeo(f: GeoFilter): Promise<GeoListing[]>;
  neighborhoodsGeo(): Promise<HoodCollection>;
  lastRun(): Promise<LastRun | null>;
  neighborhoods(): Promise<Neighborhood[]>;
}

// --- per-listing detail (GET /api/listings/{cl_post_id}) -------------------
// Negotiation-intelligence payload for one listing (active OR delisted). No
// opaque scores: leverage is broken into five components, each carrying its raw
// inputs + sample size so thin data renders honestly rather than faking rigor.

// Ascending price observations — usually a single point (no changes seen yet).
export interface PricePoint {
  price: number;
  observed_at: string; // ISO datetime
}

// Active hood×beds comp bucket. Stats null when n < 4 (too thin to trust).
export interface CompStats {
  n: number;
  median: number | null;
  p25: number | null;
  p75: number | null;
  percentile: number | null; // share of the bucket priced <= this listing, 0..1
}

export interface RepostMember {
  cl_post_id: number;
  title: string;
  price: number | null;
  first_seen: string;
  delisted_at: string | null;
  is_self: boolean;
}

export interface RepostGroup {
  group_id: string;
  total_listings: number;
  group_first_seen: string;
  members: RepostMember[];
}

export interface Lifecycle {
  posted_at: string | null;
  first_seen: string;
  last_seen: string;
  delisted_at: string | null;
  days_on_market: number | null;
  status: 'active' | 'delisted';
}

export interface PostMortem {
  final_price: number | null;
  initial_price: number | null;
  total_cut_pct: number | null; // signed fraction, clamped <= 0; null = no cuts
  days_tracked: number;
}

// The five transparent leverage components — each pairs a signal with its inputs.
export interface LeverageComponents {
  price_position: { percentile: number | null; n: number };
  market_time: {
    ratio: number | null; // dom / bucket median dom
    dom: number;
    norm_median: number | null;
    norm_n: number | null;
    scope: 'neighborhood' | 'citywide' | null; // citywide = fallback (flag it)
  };
  cuts: { count: number; cumulative_pct: number }; // cumulative_pct signed, <= 0
  repost_persistence: { group_size: number; group_days: number | null };
  competition: { active_comps: number };
}

export interface Leverage {
  tier: LeverageTier | null;
  reason: 'insufficient_data' | null; // set when tier is null
  components: LeverageComponents;
}

export interface ListingDetail {
  listing: Listing;
  price_timeline: PricePoint[]; // ascending
  comps: CompStats;
  repost_group: RepostGroup | null;
  lifecycle: Lifecycle;
  post_mortem: PostMortem | null;
  leverage: Leverage;
}

// --- Gone: recently-delisted archive feed ---------------------------------
// Delisted rows are the closest public signal to "what actually rents" — the
// asking price at the moment a unit disappeared. Archive mode (status=delisted)
// carries these extra fields on top of a normal list row.

export interface DelistedListing extends Listing {
  delisted_at: string; // ISO datetime the listing dropped off
  final_price: number | null; // == price at delist
  total_cut_pct: number | null; // signed fraction over its life; null if <2 obs
}

// Gone-feed query: same core filters as Listings, pinned to archive mode.
export interface GoneFilter {
  hood?: number;
  beds?: number;
  min_price?: number;
  max_price?: number;
  status: 'delisted';
  page?: number;
}

// --- negotiation climate (GET /api/stats/negotiation) ----------------------
// Renter-leverage view: how fast listings clear, how soon/deep landlords cut,
// and the active leverage mix. Metrics are honestly sparse early — buckets
// carry an `n` and light up automatically as the tracker accrues history.

export type NegotiationFilter = Pick<StatsFilter, 'hood' | 'beds'>;

export interface NegotiationBedsBucket {
  beds: number; // 0 = studio
  median_days: number; // median days listed before delisting
  n: number;
}

export interface NegotiationHoodBucket {
  neighborhood_id: number;
  name: string;
  median_days: number;
  n: number;
}

// Signed-magnitude cut bins (fractions): 0–.02, .02–.05, .05–.10, .10–.15, .15–1.
export interface NegotiationCutBin {
  min: number;
  max: number;
  count: number;
}

// Top active listings by cut depth. cut_pct is signed negative (the drop).
export interface NegotiationActiveCut {
  cl_post_id: number;
  title: string;
  price: number; // current asking
  initial_price: number;
  cut_pct: number; // signed fraction, e.g. -0.12
  neighborhood: string | null;
  days_on_market: number;
}

export interface NegotiationLeverageMix {
  strong: number;
  moderate: number;
  limited: number;
  insufficient: number;
}

export interface NegotiationResponse {
  time_to_delist: {
    by_beds: NegotiationBedsBucket[];
    by_hood: NegotiationHoodBucket[];
  };
  days_to_first_cut: { median_days: number | null; n: number };
  cut_depth: NegotiationCutBin[];
  biggest_active_cuts: NegotiationActiveCut[];
  leverage_mix: NegotiationLeverageMix; // active listings
}

// --- methodology (GET /api/meta/methodology) -------------------------------
// Self-describing spec of the leverage model: one block per component (raw
// inputs + named threshold constants), the tier rule, and honest caveats.
// Powers the /methodology credibility page; thresholds mirror the code.

export interface MethodologyComponent {
  name: string;
  description: string;
  inputs: string[];
  thresholds: Record<string, number>;
}

export interface MethodologyTiers {
  rule: string;
  points: string[];
  strong_min_points: number;
  moderate_min_points: number;
  insufficient_data: {
    min_informative_components: number;
    reason: string;
  };
}

export interface MethodologyResponse {
  components: MethodologyComponent[];
  tiers: MethodologyTiers;
  caveats: string[];
}
