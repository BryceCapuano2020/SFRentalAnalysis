// Listings-page filter state, mirrored to the URL query string so reloads and
// deep links preserve every chip/dropdown/price/sort/page (mirrors the Dashboard
// useFilters pattern). Pure parse/serialize + guard helpers are unit-tested;
// useListingFilters wires them to the URL with replace-style updates.

import type { HousingType, ListingSort, ListingsFilter } from '../api/types';
import {
  bedsToApi,
  parseBedsRange,
  serializeBedsRange,
  type BedsRange,
} from './filters';
import { useUrlState } from './useUrlState';

export type SortKey =
  | 'price'
  | 'beds'
  | 'sqft'
  | 'posted'
  | 'dom'
  | 'vs_market'
  | 'price_cut';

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
];
// 'dom'/'vs_market'/'price_cut' are computed sorts with no supporting index
// (backend queries.py _SORT_COLS) — keep the default off them so that cost
// only lands on explicit user opt-in (clicking a column header).
const DEFAULT_SORT: SortKey = 'posted';

// Active listings on-market >= this many days read as stale (= negotiable).
export const STALE_DOM = 30;

export interface ListingFilters extends BedsRange {
  hood?: number;
  minPrice: string;
  maxPrice: string;
  concession: boolean;
  drops: boolean; // latest change was a price cut
  new24: boolean; // first seen within 24h
  stale: boolean; // on-market >= STALE_DOM days
  reposted: boolean;
  pets: boolean;
  laundry: boolean; // laundry === in_unit
  parking: boolean;
  housingType?: HousingType;
  sortKey: SortKey;
  sortDesc: boolean;
  page: number;
}

const num = (v: string | null): number | undefined =>
  v && /^\d+$/.test(v) ? Number(v) : undefined;

// Max digits a price accepts — plenty for any real SF rent, and tight enough
// that Number() stays exact so a pasted/hand-edited value can't silently
// become an imprecise float (filterGuard, toApiFilter both do Number(...)).
const MAX_PRICE_DIGITS = 7; // up to $9,999,999/mo

// Sanitize a price input to a non-negative integer string: strip everything
// but digits (kills "-", ".", "e" from negative/decimal/scientific input),
// cap the length, and drop leading zeros. Used on every keystroke so the
// input, the URL, and the API filter can never disagree.
export function sanitizePriceInput(v: string): string {
  const digits = v.replace(/\D/g, '').slice(0, MAX_PRICE_DIGITS);
  return digits.replace(/^0+(?=\d)/, '');
}

export function parseListingFilters(p: URLSearchParams): ListingFilters {
  const flag = (k: string) => p.get(k) === '1';
  const priceRaw = (k: string) => {
    const v = p.get(k);
    return v && /^\d+$/.test(v) && v.length <= MAX_PRICE_DIGITS ? v : '';
  };
  const sortRaw = p.get('sort') as SortKey | null;
  const htRaw = p.get('htype') as HousingType | null;
  return {
    hood: num(p.get('hood')),
    ...parseBedsRange(p),
    minPrice: priceRaw('min'),
    maxPrice: priceRaw('max'),
    concession: flag('concession'),
    drops: flag('drops'),
    new24: flag('new24'),
    stale: flag('stale'),
    reposted: flag('reposted'),
    pets: flag('pets'),
    laundry: flag('laundry'),
    parking: flag('parking'),
    housingType: htRaw && HOUSING_TYPES.includes(htRaw) ? htRaw : undefined,
    sortKey: sortRaw && SORT_KEYS.includes(sortRaw) ? sortRaw : DEFAULT_SORT,
    sortDesc: p.get('dir') !== 'asc',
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
  serializeBedsRange(f, p);
  set('min', f.minPrice);
  set('max', f.maxPrice);
  flag('concession', f.concession);
  flag('drops', f.drops);
  flag('new24', f.new24);
  flag('stale', f.stale);
  flag('reposted', f.reposted);
  flag('pets', f.pets);
  flag('laundry', f.laundry);
  flag('parking', f.parking);
  set('htype', f.housingType);
  if (f.sortKey !== DEFAULT_SORT) set('sort', f.sortKey);
  if (!f.sortDesc) p.set('dir', 'asc');
  if (f.page > 1) set('page', f.page);
  return p;
}

// Map UI filter state onto the API contract.
export function toApiFilter(f: ListingFilters): ListingsFilter {
  return {
    hood: f.hood,
    ...bedsToApi(f),
    min_price: f.minPrice ? Number(f.minPrice) : undefined,
    max_price: f.maxPrice ? Number(f.maxPrice) : undefined,
    has_concession: f.concession || undefined,
    has_price_cut: f.drops || undefined,
    first_seen_hours: f.new24 ? 24 : undefined,
    min_dom: f.stale ? STALE_DOM : undefined,
    reposted: f.reposted || undefined,
    pets: f.pets ? 'any' : undefined,
    laundry_in_unit: f.laundry || undefined,
    parking: f.parking || undefined,
    housing_type: f.housingType,
    sort: `${f.sortDesc ? '-' : ''}${f.sortKey}` as ListingSort,
    page: f.page,
  };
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
  const [filters, update] = useUrlState(parseListingFilters, (patch, current) => {
    const next = { ...current, ...patch };
    // Any filter change resets to page 1 unless the page itself moved.
    if (!('page' in patch)) next.page = 1;
    return serializeListingFilters(next);
  });
  return { filters, update };
}
