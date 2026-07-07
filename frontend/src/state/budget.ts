// Budget-explorer state persisted in the URL (DESIGN.md §9): a monthly budget
// ceiling + optional beds filter. Pure parse/serialize helpers are unit-tested;
// the hook wires them to the query string like the dashboard filters.

import { BED_OPTIONS } from './filters';
import { useUrlState } from './useUrlState';

export interface BudgetState {
  maxPrice: number;
  beds?: number; // 0 = studio; omit = all
}

export const DEFAULT_BUDGET = 3500;
export const BUDGET_PRESETS = [2000, 3000, 4000, 5000];

export function parseBudget(p: URLSearchParams): BudgetState {
  const priceRaw = p.get('max_price');
  const bedsRaw = p.get('beds');
  const maxPrice =
    priceRaw && /^\d+$/.test(priceRaw) && Number(priceRaw) > 0
      ? Number(priceRaw)
      : DEFAULT_BUDGET;
  // Out-of-range beds (e.g. ?beds=99) would leave the select blank while the
  // "5+ BR" copy still claims it's active — ignore anything outside the
  // select's own options instead of passing it through.
  const beds =
    bedsRaw && /^\d+$/.test(bedsRaw) && BED_OPTIONS.includes(Number(bedsRaw))
      ? Number(bedsRaw)
      : undefined;
  return { maxPrice, beds };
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
  if ('beds' in f) set('beds', f.beds);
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
