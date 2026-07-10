import { describe, expect, it } from 'vitest';
import { DEFAULT_BUDGET, parseBudget, serializeBudget } from './budget';

describe('parseBudget', () => {
  it('defaults max price and leaves the beds range undefined', () => {
    expect(parseBudget(new URLSearchParams(''))).toEqual({
      maxPrice: DEFAULT_BUDGET,
      bedsMin: undefined,
      bedsMax: undefined,
    });
  });

  it('parses a positive max price and a bmin/bmax range', () => {
    expect(parseBudget(new URLSearchParams('max_price=4200&bmin=1&bmax=2'))).toEqual({
      maxPrice: 4200,
      bedsMin: 1,
      bedsMax: 2,
    });
  });

  it('maps a legacy beds= to min=max (back-compat)', () => {
    expect(parseBudget(new URLSearchParams('max_price=4200&beds=2'))).toEqual({
      maxPrice: 4200,
      bedsMin: 2,
      bedsMax: 2,
    });
  });

  it('falls back to default on non-positive or non-numeric price', () => {
    expect(parseBudget(new URLSearchParams('max_price=0')).maxPrice).toBe(
      DEFAULT_BUDGET,
    );
    expect(parseBudget(new URLSearchParams('max_price=abc')).maxPrice).toBe(
      DEFAULT_BUDGET,
    );
  });

  it('ignores out-of-range bounds instead of leaving the select blank', () => {
    expect(parseBudget(new URLSearchParams('bmin=99')).bedsMin).toBeUndefined();
    expect(parseBudget(new URLSearchParams('bmax=5')).bedsMax).toBe(5);
  });
});

describe('serializeBudget', () => {
  it('sets max price and keeps bedsMin=0 (studio)', () => {
    const out = serializeBudget(
      { maxPrice: 3000, bedsMin: 0, bedsMax: 2 },
      new URLSearchParams(),
    );
    expect(out.get('max_price')).toBe('3000');
    expect(out.get('bmin')).toBe('0');
    expect(out.get('bmax')).toBe('2');
  });

  it('drops the range when cleared, leaves untouched keys intact', () => {
    const base = new URLSearchParams('max_price=3000&bmin=1&bmax=1');
    const out = serializeBudget({ bedsMin: undefined, bedsMax: undefined }, base);
    expect(out.get('bmin')).toBeNull();
    expect(out.get('bmax')).toBeNull();
    expect(out.get('max_price')).toBe('3000');
  });
});
