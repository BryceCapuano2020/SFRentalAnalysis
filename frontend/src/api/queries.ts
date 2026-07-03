// TanStack Query hooks. last-run is polled; when its run id changes the other
// views are invalidated → the fresh-on-scrape refetch UX (DESIGN.md §9).

import { useEffect } from 'react';
import {
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query';
import { api } from './index';
import type {
  BudgetFilter,
  BudgetResponse,
  DistributionResponse,
  GeoFilter,
  GeoListing,
  HoodCollection,
  InventoryResponse,
  LastRun,
  Listing,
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

export function useLastRun(): UseQueryResult<LastRun | null> {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ['last-run'],
    // null (no runs yet) is a valid empty state, not an error → no retry-spin.
    queryFn: () => api.lastRun(),
    refetchInterval: 60_000,
    retry: false,
  });
  // invalidate data views whenever a new scrape run lands.
  useEffect(() => {
    if (q.data?.id === undefined) return;
    qc.invalidateQueries({
      predicate: (query) => query.queryKey[0] !== 'last-run',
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
  });
}

export function useDistribution(
  f: StatsFilter,
): UseQueryResult<DistributionResponse> {
  return useQuery({
    queryKey: ['distribution', f],
    queryFn: () => api.distribution(f),
    staleTime: STALE,
  });
}

export function useInventory(hood?: number): UseQueryResult<InventoryResponse> {
  return useQuery({
    queryKey: ['inventory', hood],
    queryFn: () => api.inventory({ hood }),
    staleTime: STALE,
  });
}

export function useMarketStats(): UseQueryResult<MarketResponse> {
  return useQuery({
    queryKey: ['market'],
    queryFn: () => api.market(),
    staleTime: STALE,
  });
}

export function useBudget(f: BudgetFilter): UseQueryResult<BudgetResponse> {
  return useQuery({
    queryKey: ['budget', f],
    queryFn: () => api.budget(f),
    staleTime: STALE,
  });
}

export function useScamRate(window: Window): UseQueryResult<ScamRateResponse> {
  return useQuery({
    queryKey: ['scam-rate', window],
    queryFn: () => api.scamRate({ window }),
    staleTime: STALE,
  });
}

export function usePriceCuts(window: Window): UseQueryResult<PriceCutsResponse> {
  return useQuery({
    queryKey: ['price-cuts', window],
    queryFn: () => api.priceCuts({ window }),
    staleTime: STALE,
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
  });
}

export function useListingsGeo(f: GeoFilter): UseQueryResult<GeoListing[]> {
  return useQuery({
    queryKey: ['listings-geo', f],
    queryFn: () => api.listingsGeo(f),
    staleTime: STALE,
  });
}

export function useNeighborhoodsGeo(): UseQueryResult<HoodCollection> {
  return useQuery({
    queryKey: ['neighborhoods-geo'],
    queryFn: () => api.neighborhoodsGeo(),
    staleTime: Infinity, // polygons are static
  });
}
