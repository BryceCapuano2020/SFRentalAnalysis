// Global dashboard filters persisted in the URL query string (DESIGN.md §9).
// Pure parse/serialize helpers are unit-tested; the hook wires them to the URL.

import type { BedsRangeFilter, Window } from '../api/types';
import { useUrlState } from './useUrlState';

export interface Filters extends BedsRange {
  hood?: number; // neighborhood id
  window: Window;
}

export const WINDOWS: Window[] = ['30d', '90d', '180d', '365d'];
export const BED_OPTIONS = [0, 1, 2, 3, 4, 5]; // 5 = "5+" bucket (LEAST(beds,5))

// A bedroom RANGE (min..max, inclusive) over BED_OPTIONS. Either bound
// undefined = unbounded on that side; both undefined = all sizes. One shape
// drives the shared BedroomRangeFilter control and every filter state.
export interface BedsRange {
  bedsMin?: number; // 0 = studio
  bedsMax?: number; // 5 = "5+" (open top)
}

const bedOpt = (raw: string | null): number | undefined =>
  raw && /^\d+$/.test(raw) && BED_OPTIONS.includes(Number(raw))
    ? Number(raw)
    : undefined;

// Read a beds range from URL params. New links use bmin/bmax; a legacy single
// `beds=N` (pre-range shareable link) maps to min=max=N for back-compat. A
// hand-edited inverted range (min > max) collapses to the valid max.
export function parseBedsRange(p: URLSearchParams): BedsRange {
  const legacy = bedOpt(p.get('beds'));
  const bedsMin = bedOpt(p.get('bmin')) ?? legacy;
  const bedsMax = bedOpt(p.get('bmax')) ?? legacy;
  if (bedsMin !== undefined && bedsMax !== undefined && bedsMin > bedsMax)
    return { bedsMin: bedsMax, bedsMax };
  return { bedsMin, bedsMax };
}

// Write a beds range onto a URLSearchParams: sets bmin/bmax, drops the legacy
// single-value `beds` param so old and new never disagree. Mutates `p`.
export function serializeBedsRange(r: BedsRange, p: URLSearchParams): void {
  const set = (k: string, v: number | undefined) =>
    v === undefined ? p.delete(k) : p.set(k, String(v));
  set('bmin', r.bedsMin);
  set('bmax', r.bedsMax);
  p.delete('beds');
}

// Map a UI beds range onto the API contract (snake_case, omit unset bounds).
export function bedsToApi(r: BedsRange): BedsRangeFilter {
  return { beds_min: r.bedsMin, beds_max: r.bedsMax };
}

export function parseFilters(p: URLSearchParams): Filters {
  const hoodRaw = p.get('hood');
  const win = p.get('window') as Window | null;
  const hood = hoodRaw && /^\d+$/.test(hoodRaw) ? Number(hoodRaw) : undefined;
  return {
    hood,
    ...parseBedsRange(p),
    window: win && WINDOWS.includes(win) ? win : '90d',
  };
}

export function serializeFilters(
  f: Partial<Filters>,
  base: URLSearchParams,
): URLSearchParams {
  const p = new URLSearchParams(base);
  const set = (k: string, v: number | string | undefined) => {
    if (v === undefined || v === '') p.delete(k);
    else p.set(k, String(v));
  };
  if ('hood' in f) set('hood', f.hood);
  if ('bedsMin' in f || 'bedsMax' in f)
    serializeBedsRange({ bedsMin: f.bedsMin, bedsMax: f.bedsMax }, p);
  if ('window' in f && f.window) set('window', f.window);
  return p;
}

export function useFilters() {
  const [filters, update] = useUrlState(parseFilters, (patch, _current, base) =>
    serializeFilters(patch, base),
  );
  return { filters, update };
}
