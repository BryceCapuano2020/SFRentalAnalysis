// Single source for the active ApiClient. VITE_MOCK=1 swaps the HTTP client for
// the standalone mock so the UI runs without a backend. Same interface both ways.

import { httpClient } from './client';
import { mockClient } from './mock/client';
import type { ApiClient } from './types';

export const USE_MOCK = import.meta.env.VITE_MOCK === '1';

export const api: ApiClient = USE_MOCK ? mockClient : httpClient;

export * from './types';
