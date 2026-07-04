// Shared URL-query-string state pattern: parse params into typed state, patch
// it back with `{ replace: true }` history semantics. Every *Filters/*State
// hook in this app (dashboard filters, listings filters, budget, map) is a
// thin wrapper around this — see filters.ts/listingsFilters.ts/budget.ts and
// MapView.tsx for the parse/serialize pairs.

import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';

export function useUrlState<T>(
  parse: (params: URLSearchParams) => T,
  serialize: (patch: Partial<T>, current: T, params: URLSearchParams) => URLSearchParams,
): [T, (patch: Partial<T>) => void] {
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => parse(params), [params, parse]);
  const update = useCallback(
    (patch: Partial<T>) => {
      setParams((prev) => serialize(patch, parse(prev), prev), { replace: true });
    },
    [setParams, parse, serialize],
  );
  return [state, update];
}
