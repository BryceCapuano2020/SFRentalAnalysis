// Thin typed fetch wrapper. Builds query strings, throws on non-2xx.

const BASE = '/api';

// Typed HTTP failure — carries `status` so callers can branch on it (e.g. 404
// → null) instead of pattern-matching the message string.
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly statusText: string,
    public readonly path: string,
  ) {
    super(`GET ${path} failed: ${status} ${statusText}`);
    this.name = 'ApiError';
  }
}

function toQuery(params: object): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue;
    q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : '';
}

export async function get<T>(path: string, params: object = {}): Promise<T> {
  const res = await fetch(`${BASE}${path}${toQuery(params)}`, {
    headers: { Accept: 'application/json' },
  });
  if (!res.ok) {
    throw new ApiError(res.status, res.statusText, path);
  }
  return (await res.json()) as T;
}
