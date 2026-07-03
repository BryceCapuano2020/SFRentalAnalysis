import { describe, expect, it } from 'vitest';
import { mockNegotiation } from './client';

describe('mockNegotiation', () => {
  it('exercises the full-data state (non-empty cuts + leverage)', async () => {
    const d = await mockNegotiation({});
    const total =
      d.leverage_mix.strong +
      d.leverage_mix.moderate +
      d.leverage_mix.limited +
      d.leverage_mix.insufficient;
    expect(total).toBeGreaterThan(0);
    expect(d.biggest_active_cuts.length).toBeGreaterThan(0);
    expect(d.cut_depth.reduce((s, b) => s + b.count, 0)).toBeGreaterThan(0);
    expect(d.days_to_first_cut.n).toBeGreaterThan(0);
  });

  it('caps the leaderboard at 10 and keeps cut_pct signed-negative, sorted deepest-first', async () => {
    const { biggest_active_cuts: cuts } = await mockNegotiation({});
    expect(cuts.length).toBeLessThanOrEqual(10);
    for (const c of cuts) {
      expect(c.cut_pct).toBeLessThan(0);
      expect(c.initial_price).toBeGreaterThanOrEqual(c.price);
    }
    for (let i = 1; i < cuts.length; i++)
      expect(cuts[i].cut_pct).toBeGreaterThanOrEqual(cuts[i - 1].cut_pct);
  });

  it('propagates the beds filter to every time-to-delist bucket', async () => {
    const d = await mockNegotiation({ beds: 1 });
    expect(d.time_to_delist.by_beds.every((b) => b.beds === 1)).toBe(true);
    expect(d.time_to_delist.by_beds.length).toBe(1);
  });
});
