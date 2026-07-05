import { useEffect, useState } from 'react';

// Returns `value`, delayed until it's stayed unchanged for `delayMs` — lets a
// controlled input stay fully responsive while consumers (URL/query params,
// API filters) only react once typing settles. See MapView/Listings/Budget
// price inputs for the local-draft + debounced-push pattern this composes with.
export function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}
