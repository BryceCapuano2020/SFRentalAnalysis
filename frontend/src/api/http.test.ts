import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, get } from './http';

function mockFetchOnce(res: Partial<Response>) {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({ ok: false, json: async () => ({}), ...res }),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('get', () => {
  it('throws an ApiError carrying the response status on a 404', async () => {
    mockFetchOnce({ status: 404, statusText: 'Not Found' });
    await expect(get('/listings/999')).rejects.toMatchObject(
      new ApiError(404, 'Not Found', '/listings/999'),
    );
  });

  it('throws an ApiError for other non-2xx statuses too', async () => {
    mockFetchOnce({ status: 500, statusText: 'Internal Server Error' });
    const err = await get('/stats/market').catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(500);
  });

  it('resolves with the parsed body on a 2xx response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: true, json: async () => ({ n: 1 }) }),
    );
    await expect(get('/meta/last-run')).resolves.toEqual({ n: 1 });
  });
});
