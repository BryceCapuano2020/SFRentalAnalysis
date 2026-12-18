// Single source for the active ApiClient. VITE_MOCK=1 swaps the HTTP client for
// the standalone mock so the UI runs without a backend. Same interface both ways.

import { httpClient } from './client';
import type { ApiClient } from './types';

export const USE_MOCK = import.meta.env.VITE_MOCK === '1';

export const appNow = (): Date =>
  USE_MOCK ? new Date('2026-08-30T12:00:00Z') : new Date();

// Dynamic import (not a static one) so the mock client — and its bundled
// mock/data.ts — is dead-code-eliminated from production builds.
export const api: ApiClient = USE_MOCK ? (await import('./mock/client')).mockClient : httpClient;

export const availableBeds: number[] | null = USE_MOCK ? (await import('./mock/data')).BEDS : null;

export * from './types';
