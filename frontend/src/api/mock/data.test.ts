import { describe, expect, it } from 'vitest';
import { BEDS, MARKET_MIX, ROWS, weightedMedian } from './data';

describe('market mix weights', () => {
  it('sum to one', () => {
    const total = Object.values(MARKET_MIX).reduce((t, w) => t + w, 0);
    expect(total).toBeCloseTo(1, 10);
  });

  it('weight each bedroom group by its mix share, not its row count', () => {
    const rows = [
      ...Array.from({ length: 10 }, () => ({ price: 3000, beds: 0 })),
      ...Array.from({ length: 2 }, () => ({ price: 6000, beds: 2 })),
    ];
    expect(weightedMedian(rows)).toBe(6000);
  });

  it('returns null for no rows and the plain median for one bucket', () => {
    expect(weightedMedian([])).toBeNull();
    expect(weightedMedian([1, 2, 3].map((p) => ({ price: p * 1000, beds: 1 })))).toBe(2000);
  });
});

describe('bedroom buckets in the snapshot', () => {
  it('only keeps buckets with at least 5 active listings', () => {
    for (const b of BEDS)
      expect(
        ROWS.filter((r) => r.gone === null && Math.min(r.b, 5) === b).length,
      ).toBeGreaterThanOrEqual(5);
    expect(ROWS.every((r) => BEDS.includes(Math.min(r.b, 5)))).toBe(true);
  });
});
