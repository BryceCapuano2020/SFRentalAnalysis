import { describe, expect, it } from 'vitest';
import { mockNegotiation } from './client';

describe('mockNegotiation', () => {
  it('exercises the full-data state (non-empty time-to-delist)', async () => {
    const d = await mockNegotiation({});
    expect(d.time_to_delist.by_beds.length).toBeGreaterThan(0);
    expect(d.time_to_delist.by_hood.length).toBeGreaterThan(0);
  });

  it('propagates the beds range to every time-to-delist bucket', async () => {
    const d = await mockNegotiation({ beds_min: 1, beds_max: 1 });
    expect(d.time_to_delist.by_beds.every((b) => b.beds === 1)).toBe(true);
    expect(d.time_to_delist.by_beds.length).toBe(1);
  });
});
