// Global dashboard filters persisted in the URL query string (DESIGN.md §9).
// Pure parse/serialize helpers are unit-tested; the hook wires them to the URL.

import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import type { Window } from '../api/types';

export interface Filters {
  hood?: number; // neighborhood id
  beds?: number; // 0 = studio
  window: Window;
}

export const WINDOWS: Window[] = ['30d', '90d', '180d', '365d'];
export const BED_OPTIONS = [0, 1, 2, 3, 4];

export function parseFilters(p: URLSearchParams): Filters {
  const hoodRaw = p.get('hood');
  const bedsRaw = p.get('beds');
  const win = p.get('window') as Window | null;
  const hood = hoodRaw && /^\d+$/.test(hoodRaw) ? Number(hoodRaw) : undefined;
  const beds = bedsRaw && /^\d+$/.test(bedsRaw) ? Number(bedsRaw) : undefined;
  return {
    hood,
    beds,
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
  if ('beds' in f) set('beds', f.beds);
  if ('window' in f && f.window) set('window', f.window);
  return p;
}

export function useFilters() {
  const [params, setParams] = useSearchParams();
  const filters = useMemo(() => parseFilters(params), [params]);
  const update = useCallback(
    (patch: Partial<Filters>) => {
      setParams((prev) => serializeFilters(patch, prev), { replace: true });
    },
    [setParams],
  );
  return { filters, update };
}
