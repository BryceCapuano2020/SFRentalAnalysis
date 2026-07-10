// Budget-explorer state persisted in the URL (DESIGN.md §9): a monthly budget
// ceiling + optional beds filter. Pure parse/serialize helpers are unit-tested;
// the hook wires them to the query string like the dashboard filters.

import { parseBedsRange, serializeBedsRange, type BedsRange } from './filters';
import { useUrlState } from './useUrlState';

export interface BudgetState extends BedsRange {
  maxPrice: number;
}

export const DEFAULT_BUDGET = 3500;
export const BUDGET_PRESETS = [2000, 3000, 4000, 5000];

export function parseBudget(p: URLSearchParams): BudgetState {
  const priceRaw = p.get('max_price');
  const maxPrice =
    priceRaw && /^\d+$/.test(priceRaw) && Number(priceRaw) > 0
      ? Number(priceRaw)
      : DEFAULT_BUDGET;
  // Out-of-range bounds (e.g. ?bmin=99) are dropped by parseBedsRange, so a bad
  // param can't leave the selects blank while the copy still claims a filter.
  return { maxPrice, ...parseBedsRange(p) };
}

export function serializeBudget(
  f: Partial<BudgetState>,
  base: URLSearchParams,
): URLSearchParams {
  const p = new URLSearchParams(base);
  const set = (k: string, v: number | undefined) => {
    if (v === undefined) p.delete(k);
    else p.set(k, String(v));
  };
  if ('maxPrice' in f) set('max_price', f.maxPrice);
  if ('bedsMin' in f || 'bedsMax' in f)
    serializeBedsRange({ bedsMin: f.bedsMin, bedsMax: f.bedsMax }, p);
  return p;
}

// Module-level (not an inline arrow in the hook) so its identity is stable
// across renders — useUrlState's `update` callback relies on that.
function serializeBudgetPatch(
  patch: Partial<BudgetState>,
  _current: BudgetState,
  base: URLSearchParams,
): URLSearchParams {
  return serializeBudget(patch, base);
}

export function useBudgetState() {
  const [state, update] = useUrlState(parseBudget, serializeBudgetPatch);
  return { state, update };
}
