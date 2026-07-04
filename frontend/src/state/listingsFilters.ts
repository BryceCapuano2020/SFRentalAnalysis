// Listings-page filter state, mirrored to the URL query string so reloads and
// deep links preserve every chip/dropdown/price/sort/page (mirrors the Dashboard
// useFilters pattern). Pure parse/serialize + guard helpers are unit-tested;
// useListingFilters wires them to the URL with replace-style updates.

import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import type { HousingType, ListingSort, ListingsFilter } from '../api/types';

export type SortKey =
  | 'price'
  | 'beds'
  | 'sqft'
  | 'posted'
  | 'dom'
  | 'vs_market'
  | 'price_cut'
  | 'lev';

export const HOUSING_TYPES: HousingType[] = [
  'apartment',
  'condo',
  'house',
  'townhouse',
  'duplex',
  'loft',
  'flat',
  'other',
];

const SORT_KEYS: SortKey[] = [
  'price',
  'beds',
  'sqft',
  'posted',
  'dom',
  'vs_market',
  'price_cut',
  'lev',
];
const DEFAULT_SORT: SortKey = 'posted';

// Leverage sorts one way only (strong > moderate > limited > null) — the API
// exposes `sort=lev` with no descending variant, so we pin direction for it.
const isLev = (k: SortKey): boolean => k === 'lev';

// Active listings on-market >= this many days read as stale (= negotiable).
export const STALE_DOM = 30;

export interface ListingFilters {
  hood?: number;
  beds?: number; // 0 = studio
  minPrice: string;
  maxPrice: string;
  concession: boolean;
  value: boolean; // good value (vs_market <= -0.10)
  drops: boolean; // latest change was a price cut
  new24: boolean; // first seen within 24h
  stale: boolean; // on-market >= STALE_DOM days
  reposted: boolean;
  pets: boolean;
  laundry: boolean; // laundry === in_unit
  parking: boolean;
  leverage: boolean; // strong negotiation leverage only
  housingType?: HousingType;
  sortKey: SortKey;
  sortDesc: boolean;
  page: number;
}

const num = (v: string | null): number | undefined =>
  v && /^\d+$/.test(v) ? Number(v) : undefined;

export function parseListingFilters(p: URLSearchParams): ListingFilters {
  const flag = (k: string) => p.get(k) === '1';
  const priceRaw = (k: string) => {
    const v = p.get(k);
    return v && /^\d+$/.test(v) ? v : '';
  };
  const sortRaw = p.get('sort') as SortKey | null;
  const htRaw = p.get('htype') as HousingType | null;
  return {
    hood: num(p.get('hood')),
    beds: num(p.get('beds')),
    minPrice: priceRaw('min'),
    maxPrice: priceRaw('max'),
    concession: flag('concession'),
    value: flag('value'),
    drops: flag('drops'),
    new24: flag('new24'),
    stale: flag('stale'),
    reposted: flag('reposted'),
    pets: flag('pets'),
    laundry: flag('laundry'),
    parking: flag('parking'),
    leverage: p.get('lev') === 'strong',
    housingType: htRaw && HOUSING_TYPES.includes(htRaw) ? htRaw : undefined,
    sortKey: sortRaw && SORT_KEYS.includes(sortRaw) ? sortRaw : DEFAULT_SORT,
    // `dir` is meaningless for leverage — force its single strong-first order.
    sortDesc: sortRaw === 'lev' ? true : p.get('dir') !== 'asc',
    page: Math.max(1, num(p.get('page')) ?? 1),
  };
}

export function serializeListingFilters(f: ListingFilters): URLSearchParams {
  const p = new URLSearchParams();
  const set = (k: string, v: number | string | undefined) => {
    if (v === undefined || v === '') return;
    p.set(k, String(v));
  };
  const flag = (k: string, v: boolean) => {
    if (v) p.set(k, '1');
  };
  set('hood', f.hood);
  set('beds', f.beds);
  set('min', f.minPrice);
  set('max', f.maxPrice);
  flag('concession', f.concession);
  flag('value', f.value);
  flag('drops', f.drops);
  flag('new24', f.new24);
  flag('stale', f.stale);
  flag('reposted', f.reposted);
  flag('pets', f.pets);
  flag('laundry', f.laundry);
  flag('parking', f.parking);
  if (f.leverage) p.set('lev', 'strong');
  set('htype', f.housingType);
  if (f.sortKey !== DEFAULT_SORT) set('sort', f.sortKey);
  if (!f.sortDesc && !isLev(f.sortKey)) p.set('dir', 'asc');
  if (f.page > 1) set('page', f.page);
  return p;
}

// Map UI filter state onto the API contract.
export function toApiFilter(f: ListingFilters): ListingsFilter {
  return {
    hood: f.hood,
    beds: f.beds,
    min_price: f.minPrice ? Number(f.minPrice) : undefined,
    max_price: f.maxPrice ? Number(f.maxPrice) : undefined,
    has_concession: f.concession || undefined,
    has_price_cut: f.drops || undefined,
    value: f.value ? 'good' : undefined,
    first_seen_hours: f.new24 ? 24 : undefined,
    min_dom: f.stale ? STALE_DOM : undefined,
    reposted: f.reposted || undefined,
    pets: f.pets ? 'any' : undefined,
    laundry_in_unit: f.laundry || undefined,
    parking: f.parking || undefined,
    leverage: f.leverage ? 'strong' : undefined,
    housing_type: f.housingType,
    // Leverage has no `-` variant server-side; every other key is directional.
    sort: (isLev(f.sortKey)
      ? 'lev'
      : `${f.sortDesc ? '-' : ''}${f.sortKey}`) as ListingSort,
    page: f.page,
  };
}

// True when any filter OTHER than `leverage` is active — used to disclose that
// an empty leverage result is also constrained by a stacked hood/beds/etc.
export function hasNonLeverageFilter(f: ListingFilters): boolean {
  return (
    f.hood !== undefined ||
    f.beds !== undefined ||
    f.minPrice !== '' ||
    f.maxPrice !== '' ||
    f.housingType !== undefined ||
    f.concession ||
    f.value ||
    f.drops ||
    f.new24 ||
    f.stale ||
    f.reposted ||
    f.pets ||
    f.laundry ||
    f.parking
  );
}

// Contradictory selections we resolve client-side rather than query the API for.
export type FilterGuard = 'exclusive' | 'inverted' | null;
export function filterGuard(f: ListingFilters): FilterGuard {
  if (f.new24 && f.stale) return 'exclusive'; // <24h old AND 30+ days old
  const min = f.minPrice ? Number(f.minPrice) : undefined;
  const max = f.maxPrice ? Number(f.maxPrice) : undefined;
  if (min !== undefined && max !== undefined && min > max) return 'inverted';
  return null;
}

export function useListingFilters() {
  const [params, setParams] = useSearchParams();
  const filters = useMemo(() => parseListingFilters(params), [params]);
  const update = useCallback(
    (patch: Partial<ListingFilters>) => {
      setParams(
        (prev) => {
          const next = { ...parseListingFilters(prev), ...patch };
          // Any filter change resets to page 1 unless the page itself moved.
          if (!('page' in patch)) next.page = 1;
          return serializeListingFilters(next);
        },
        { replace: true },
      );
    },
    [setParams],
  );
  return { filters, update };
}
