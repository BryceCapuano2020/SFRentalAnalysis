// TanStack Query hooks. last-run is polled; when its run id changes the other
// views are invalidated → the fresh-on-scrape refetch UX (DESIGN.md §9).

import { useEffect, useRef } from 'react';
import {
  keepPreviousData,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query';
import { api } from './index';
import type {
  BudgetFilter,
  BudgetResponse,
  DelistedListing,
  DistributionResponse,
  GateAccuracyResponse,
  GeoFilter,
  GeoListing,
  GoneFilter,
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
  StatsFilter,
  TrendsResponse,
  VelocityResponse,
  Window,
} from './types';

const STALE = 60_000;

// Query keys exempt from run-invalidation: last-run itself + static reference
// data (staleTime Infinity doesn't shield it from an explicit invalidate).
const STATIC_KEYS = new Set([
  'last-run',
  'neighborhoods',
  'neighborhoods-geo',
  'methodology',
]);

// Ref-guarded run-id gate: invalidate only on a genuine advance. Adopts the
// first observed id (hydration) and ignores unchanged ids (remounts) so
// navigation returns don't restage a full refetch. Mutates `seen`.
export function advancedRun(
  seen: { current: number | undefined },
  id: number | undefined,
): boolean {
  if (id === undefined) return false;
  if (seen.current === undefined || id === seen.current) {
    seen.current = id;
    return false;
  }
  seen.current = id;
  return true;
}

export function useLastRun(): UseQueryResult<LastRun | null> {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ['last-run'],
    // null (no runs yet) is a valid empty state, not an error → no retry-spin.
    queryFn: () => api.lastRun(),
    refetchInterval: 60_000,
    retry: false,
  });
  // Invalidate data views only on a genuine run-id advance (see advancedRun).
  const seenId = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (!advancedRun(seenId, q.data?.id)) return;
    qc.invalidateQueries({
      predicate: (query) => !STATIC_KEYS.has(query.queryKey[0] as string),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q.data?.id]);
  return q;
}

export function useNeighborhoods(): UseQueryResult<Neighborhood[]> {
  return useQuery({
    queryKey: ['neighborhoods'],
    queryFn: () => api.neighborhoods(),
    staleTime: Infinity,
  });
}

export function useTrends(f: StatsFilter): UseQueryResult<TrendsResponse> {
  return useQuery({
    queryKey: ['trends', f],
    queryFn: () => api.trends(f),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useNeighborhoodStats(): UseQueryResult<NeighborhoodStatsResponse> {
  return useQuery({
    queryKey: ['neighborhood-stats'],
    queryFn: () => api.neighborhoodStats(),
    staleTime: STALE,
  });
}

export function useVelocity(f: StatsFilter): UseQueryResult<VelocityResponse> {
  return useQuery({
    queryKey: ['velocity', f],
    queryFn: () => api.velocity(f),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useDistribution(
  f: StatsFilter,
): UseQueryResult<DistributionResponse> {
  return useQuery({
    queryKey: ['distribution', f],
    queryFn: () => api.distribution(f),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useInventory(
  f: Pick<StatsFilter, 'hood' | 'beds'>,
): UseQueryResult<InventoryResponse> {
  return useQuery({
    queryKey: ['inventory', f],
    queryFn: () => api.inventory(f),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useMarketStats(): UseQueryResult<MarketResponse> {
  return useQuery({
    queryKey: ['market'],
    queryFn: () => api.market(),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useBudget(f: BudgetFilter): UseQueryResult<BudgetResponse> {
  return useQuery({
    queryKey: ['budget', f],
    queryFn: () => api.budget(f),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useScamRate(window: Window): UseQueryResult<ScamRateResponse> {
  return useQuery({
    queryKey: ['scam-rate', window],
    queryFn: () => api.scamRate({ window }),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useGateAccuracy(): UseQueryResult<GateAccuracyResponse> {
  return useQuery({
    queryKey: ['gate-accuracy'],
    queryFn: () => api.gateAccuracy(),
    staleTime: STALE,
  });
}

export function usePriceCuts(window: Window): UseQueryResult<PriceCutsResponse> {
  return useQuery({
    queryKey: ['price-cuts', window],
    queryFn: () => api.priceCuts({ window }),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useListings(
  f: ListingsFilter,
  enabled = true, // gated off for contradictory filters (no wasted request)
): UseQueryResult<Paginated<Listing>> {
  return useQuery({
    queryKey: ['listings', f],
    queryFn: () => api.listings(f),
    staleTime: STALE,
    enabled,
    placeholderData: keepPreviousData,
  });
}

export function useListingsGeo(f: GeoFilter): UseQueryResult<GeoListing[]> {
  return useQuery({
    queryKey: ['listings-geo', f],
    queryFn: () => api.listingsGeo(f),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

export function useNeighborhoodsGeo(): UseQueryResult<HoodCollection> {
  return useQuery({
    queryKey: ['neighborhoods-geo'],
    queryFn: () => api.neighborhoodsGeo(),
    staleTime: Infinity, // polygons are static
  });
}

// Per-listing negotiation-intelligence detail. `enabled` gates on a valid id so
// a bad/missing route param doesn't fire a doomed request. A 404 (unknown /
// rejected listing) is a definitive answer, not an error — swallow it to `null`
// so the page shows its not-found state without React Query logging the throw.
// Non-404 failures still reject.
export function useListingDetail(
  id: number | undefined,
): UseQueryResult<ListingDetail | null> {
  return useQuery({
    queryKey: ['listing-detail', id],
    queryFn: async () => {
      try {
        return await api.listingDetail(id as number);
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      }
    },
    enabled: id != null && Number.isFinite(id),
    staleTime: STALE,
    retry: false,
  });
}

// --- Gone: recently-delisted archive feed ----------------------------------
// Reuses the /listings surface in archive mode (status=delisted). Rows carry
// delisted_at/final_price/total_cut_pct on top of the normal list shape; the
// status flag keeps its query key distinct from the active Listings page.
export function useDelistedListings(
  f: GoneFilter,
): UseQueryResult<Paginated<DelistedListing>> {
  return useQuery({
    queryKey: ['listings', f],
    queryFn: () =>
      api.listings(f as unknown as ListingsFilter) as Promise<
        Paginated<DelistedListing>
      >,
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

// --- negotiation climate ----------------------------------------------------
// Standalone endpoint kept off the ApiClient interface; dispatches on USE_MOCK
// so the mock path (mockNegotiation) and the live GET share one hook. hood/beds
// flow through the global filters; run-invalidation applies (key not static).
import { ApiError, get } from './http';
import { USE_MOCK } from './index';
import type {
  MethodologyResponse,
  NegotiationFilter,
  NegotiationResponse,
} from './types';

export function useNegotiation(
  f: NegotiationFilter,
): UseQueryResult<NegotiationResponse> {
  return useQuery({
    queryKey: ['negotiation', f],
    queryFn: () =>
      USE_MOCK
        ? import('./mock/client').then((m) => m.mockNegotiation(f))
        : get<NegotiationResponse>('/stats/negotiation', f),
    staleTime: STALE,
    placeholderData: keepPreviousData,
  });
}

// Self-describing leverage spec — static reference data (never run-invalidated).
// Dispatches on USE_MOCK so the mock parity copy and the live GET share one hook.
export function useMethodology(): UseQueryResult<MethodologyResponse> {
  return useQuery({
    queryKey: ['methodology'],
    queryFn: () =>
      USE_MOCK
        ? import('./mock/client').then((m) => m.mockMethodology())
        : get<MethodologyResponse>('/meta/methodology'),
    staleTime: Infinity,
    retry: false, // static endpoint — fail fast to the error state, no retry spin
  });
}
