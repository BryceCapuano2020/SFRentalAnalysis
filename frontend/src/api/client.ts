// HTTP-backed ApiClient over the DESIGN.md §8 REST surface (base /api).
//
// Contract assumptions beyond the doc's column sketches:
//   - /stats/trends       → { series: [{ beds, points: [{day,p25,median,p75,n}] }] }
//   - /stats/velocity     → { median_dom, distribution: [{label,count}] }
//   - /stats/distribution → { buckets: [{min,max,count}] }
//   - /stats/inventory    → { counts: [{beds,count}] }
//   - /stats/price-cuts   → { events: [{day,reposts,price_cuts}], avg_cut_pct }
//   - /stats/scam-rate    → { points: [{day,rejected_rule,rejected_llm,accepted,scam_rate}], overall_rate }
//   - /stats/scam-reasons → { reasons: [{reason_code,count}] }, ranked desc
//   - /stats/gate-accuracy → { days, m1_escape_rate, m1_flagged_after_accept,
//                             m1_accepted, m2_wrongful_hide_rate, m2_proven_legit,
//                             m2_hidden_non_flagged }
//   - /listings           → { data, page, total } envelope; each row flattens
//                           neighborhood name + days_on_market.
// A later integration agent adjusts these mappings if the API diverges.

import { get } from './http';
import type {
  ApiClient,
  BudgetFilter,
  BudgetResponse,
  DistributionResponse,
  GateAccuracyResponse,
  GeoFilter,
  GeoListing,
  HoodCollection,
  InventoryResponse,
  LastRun,
  Listing,
  ListingDetail,
  ListingsFilter,
  MarketResponse,
  Neighborhood,
  NeighborhoodStatsResponse,
  Paginated,
  PriceCutsResponse,
  ScamRateResponse,
  ScamReasonsResponse,
  StatsFilter,
  TrendsResponse,
  VelocityResponse,
} from './types';

export const httpClient: ApiClient = {
  trends: (f: StatsFilter) => get<TrendsResponse>('/stats/trends', f),
  neighborhoodStats: () =>
    get<NeighborhoodStatsResponse>('/stats/neighborhoods'),
  velocity: (f: StatsFilter) => get<VelocityResponse>('/stats/velocity', f),
  distribution: (f: StatsFilter) =>
    get<DistributionResponse>('/stats/distribution', f),
  inventory: (f) => get<InventoryResponse>('/stats/inventory', f),
  market: () => get<MarketResponse>('/stats/market'),
  budget: (f: BudgetFilter) => get<BudgetResponse>('/stats/budget', f),
  priceCuts: (f) => get<PriceCutsResponse>('/stats/price-cuts', f),
  scamRate: (f) => get<ScamRateResponse>('/stats/scam-rate', f),
  scamReasons: () => get<ScamReasonsResponse>('/stats/scam-reasons'),
  gateAccuracy: () => get<GateAccuracyResponse>('/stats/gate-accuracy'),
  listings: (f: ListingsFilter) => get<Paginated<Listing>>('/listings', f),
  listingDetail: (id: number) => get<ListingDetail>(`/listings/${id}`),
  listingsGeo: (f: GeoFilter) => get<GeoListing[]>('/listings/geo', f),
  neighborhoodsGeo: () => get<HoodCollection>('/meta/neighborhoods.geojson'),
  lastRun: () => get<LastRun | null>('/meta/last-run'),
  neighborhoods: () => get<Neighborhood[]>('/meta/neighborhoods'),
};
