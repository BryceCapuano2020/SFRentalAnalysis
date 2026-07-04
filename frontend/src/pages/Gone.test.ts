import { describe, expect, it } from 'vitest';
import { hasCuts, isSameCycle } from './Gone';

describe('hasCuts (Δ column guard)', () => {
  it('is false when every loaded row has a null lifetime cut', () => {
    expect(hasCuts([{ total_cut_pct: null }, { total_cut_pct: null }])).toBe(false);
    expect(hasCuts([])).toBe(false);
  });

  it('self-restores once any row carries a cut', () => {
    expect(hasCuts([{ total_cut_pct: null }, { total_cut_pct: -0.05 }])).toBe(true);
    // A recorded 0 still counts as data (not the null "no cuts" sentinel).
    expect(hasCuts([{ total_cut_pct: 0 }])).toBe(true);
  });
});

describe('isSameCycle (DOM=0 archive noise)', () => {
  it('flags same-cycle delists (DOM 0) only', () => {
    expect(isSameCycle(0)).toBe(true);
    expect(isSameCycle(1)).toBe(false);
    expect(isSameCycle(null)).toBe(false);
  });
});
