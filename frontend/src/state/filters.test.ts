import { describe, expect, it } from 'vitest';
import {
  parseBedsRange,
  parseFilters,
  serializeBedsRange,
  serializeFilters,
} from './filters';

describe('parseFilters', () => {
  it('defaults window to 90d and leaves hood/beds range undefined', () => {
    const f = parseFilters(new URLSearchParams(''));
    expect(f).toEqual({
      hood: undefined,
      bedsMin: undefined,
      bedsMax: undefined,
      window: '90d',
    });
  });

  it('parses hood + a bmin/bmax range and a known window', () => {
    const f = parseFilters(new URLSearchParams('hood=4&bmin=1&bmax=3&window=180d'));
    expect(f).toEqual({ hood: 4, bedsMin: 1, bedsMax: 3, window: '180d' });
  });

  it('ignores non-numeric hood/bounds and unknown window', () => {
    const f = parseFilters(new URLSearchParams('hood=abc&bmin=x&window=5y'));
    expect(f).toEqual({
      hood: undefined,
      bedsMin: undefined,
      bedsMax: undefined,
      window: '90d',
    });
  });
});

describe('parseBedsRange', () => {
  it('maps a legacy single beds= to min=max (back-compat)', () => {
    expect(parseBedsRange(new URLSearchParams('beds=2'))).toEqual({
      bedsMin: 2,
      bedsMax: 2,
    });
  });

  it('prefers bmin/bmax over a legacy beds= when both present', () => {
    expect(parseBedsRange(new URLSearchParams('beds=2&bmin=1&bmax=3'))).toEqual({
      bedsMin: 1,
      bedsMax: 3,
    });
  });

  it('drops out-of-range bounds and collapses an inverted range', () => {
    expect(parseBedsRange(new URLSearchParams('bmin=99'))).toEqual({
      bedsMin: undefined,
      bedsMax: undefined,
    });
    expect(parseBedsRange(new URLSearchParams('bmin=4&bmax=1'))).toEqual({
      bedsMin: 1,
      bedsMax: 1,
    });
  });

  it('accepts an open-ended bound on one side', () => {
    expect(parseBedsRange(new URLSearchParams('bmin=2'))).toEqual({
      bedsMin: 2,
      bedsMax: undefined,
    });
    expect(parseBedsRange(new URLSearchParams('bmax=3'))).toEqual({
      bedsMin: undefined,
      bedsMax: 3,
    });
  });
});

describe('serializeBedsRange', () => {
  it('writes bmin/bmax and clears the legacy beds param', () => {
    const p = new URLSearchParams('beds=2');
    serializeBedsRange({ bedsMin: 0, bedsMax: 3 }, p);
    expect(p.get('bmin')).toBe('0'); // studio kept, not dropped
    expect(p.get('bmax')).toBe('3');
    expect(p.get('beds')).toBeNull();
  });

  it('deletes bounds that are unset', () => {
    const p = new URLSearchParams('bmin=1&bmax=3');
    serializeBedsRange({ bedsMin: undefined, bedsMax: undefined }, p);
    expect(p.get('bmin')).toBeNull();
    expect(p.get('bmax')).toBeNull();
  });
});

describe('serializeFilters', () => {
  it('sets provided keys and drops undefined ones', () => {
    const base = new URLSearchParams('hood=2&bmin=1&bmax=1&window=90d');
    const out = serializeFilters({ hood: undefined, window: '30d' }, base);
    expect(out.get('hood')).toBeNull();
    expect(out.get('bmin')).toBe('1'); // untouched
    expect(out.get('window')).toBe('30d');
  });

  it('keeps bedsMin=0 (studio) rather than dropping it', () => {
    const out = serializeFilters({ bedsMin: 0, bedsMax: 2 }, new URLSearchParams());
    expect(out.get('bmin')).toBe('0');
    expect(out.get('bmax')).toBe('2');
  });
});
