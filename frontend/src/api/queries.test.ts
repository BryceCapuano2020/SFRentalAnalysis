import { createElement, type ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from './http';
import { advancedRun, useListingDetail } from './queries';

const { listingDetail } = vi.hoisted(() => ({ listingDetail: vi.fn() }));
vi.mock('./index', () => ({ api: { listingDetail } }));

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return createElement(QueryClientProvider, { client: qc }, children);
}

describe('advancedRun', () => {
  it('adopts the first observed id without invalidating (hydration)', () => {
    const seen = { current: undefined as number | undefined };
    expect(advancedRun(seen, 100)).toBe(false);
    expect(seen.current).toBe(100);
  });

  it('ignores an unchanged id (remount / navigation return)', () => {
    const seen = { current: 100 as number | undefined };
    expect(advancedRun(seen, 100)).toBe(false);
    expect(seen.current).toBe(100);
  });

  it('invalidates on a genuine id advance and records it', () => {
    const seen = { current: 100 as number | undefined };
    expect(advancedRun(seen, 101)).toBe(true);
    expect(seen.current).toBe(101);
  });

  it('does nothing while the id is undefined (no runs yet)', () => {
    const seen = { current: undefined as number | undefined };
    expect(advancedRun(seen, undefined)).toBe(false);
    expect(seen.current).toBeUndefined();
  });
});

describe('useListingDetail', () => {
  it('resolves to null on a 404 ApiError (unknown/rejected listing)', async () => {
    listingDetail.mockRejectedValueOnce(new ApiError(404, 'Not Found', '/listings/999'));
    const { result } = renderHook(() => useListingDetail(999), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current.data).toBeNull();
  });

  it('still rejects on a non-404 ApiError', async () => {
    listingDetail.mockRejectedValueOnce(new ApiError(500, 'Internal Server Error', '/listings/1'));
    const { result } = renderHook(() => useListingDetail(1), { wrapper });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.error).toBeInstanceOf(ApiError);
  });
});
