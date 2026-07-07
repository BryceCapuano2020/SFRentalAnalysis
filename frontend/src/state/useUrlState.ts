// Shared URL-query-string state pattern: parse params into typed state, patch
// it back with `{ replace: true }` history semantics. Every *Filters/*State
// hook in this app (dashboard filters, listings filters, budget, map) is a
// thin wrapper around this — see filters.ts/listingsFilters.ts/budget.ts and
// MapView.tsx for the parse/serialize pairs.

import { useCallback, useMemo, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';

export function useUrlState<T>(
  parse: (params: URLSearchParams) => T,
  serialize: (patch: Partial<T>, current: T, params: URLSearchParams) => URLSearchParams,
): [T, (patch: Partial<T>, opts?: { replace?: boolean }) => void] {
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => parse(params), [params, parse]);

  // Callers routinely pass inline parse/serialize closures that get a fresh
  // identity every render, and react-router's own `setParams` is no better —
  // it's memoized against `searchParams`, which changes on every navigation,
  // i.e. every time `update` itself is called. Read everything through refs so
  // `update` has one identity for the component's lifetime; otherwise effects
  // that depend on `update` re-fire on every render (or every URL change)
  // instead of only when the state they actually watch changes.
  const parseRef = useRef(parse);
  parseRef.current = parse;
  const serializeRef = useRef(serialize);
  serializeRef.current = serialize;
  const setParamsRef = useRef(setParams);
  setParamsRef.current = setParams;

  // Filter/sort tweaks default to `replace` so rapid edits don't spam history;
  // discrete navigations (pagination) pass `{ replace: false }` to push instead,
  // so Back steps through pages one at a time.
  const update = useCallback((patch: Partial<T>, opts?: { replace?: boolean }) => {
    setParamsRef.current(
      (prev) => serializeRef.current(patch, parseRef.current(prev), prev),
      { replace: opts?.replace ?? true },
    );
  }, []);
  return [state, update];
}
