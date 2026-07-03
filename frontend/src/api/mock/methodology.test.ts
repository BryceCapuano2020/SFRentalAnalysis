import { describe, expect, it } from 'vitest';
import { mockMethodology } from './client';

// Parity guard: the mock copy must stay a faithful stand-in for the live
// /api/meta/methodology payload so the /methodology page renders identically.
describe('mockMethodology', () => {
  it('returns the five leverage components with inputs + thresholds', async () => {
    const m = await mockMethodology();
    expect(m.components.map((c) => c.name)).toEqual([
      'price_position',
      'market_time',
      'cuts',
      'repost_persistence',
      'competition',
    ]);
    for (const c of m.components) {
      expect(c.description.length).toBeGreaterThan(0);
      expect(c.inputs.length).toBeGreaterThan(0);
      expect(Object.keys(c.thresholds).length).toBeGreaterThan(0);
    }
  });

  it('carries the tier rule with one point per graded signal', async () => {
    const { tiers } = await mockMethodology();
    expect(tiers.strong_min_points).toBe(3);
    expect(tiers.moderate_min_points).toBe(1);
    expect(tiers.points.length).toBe(5);
    expect(tiers.insufficient_data.reason.length).toBeGreaterThan(0);
  });

  it('states honest data caveats', async () => {
    const { caveats } = await mockMethodology();
    expect(caveats.length).toBeGreaterThanOrEqual(3);
  });
});
