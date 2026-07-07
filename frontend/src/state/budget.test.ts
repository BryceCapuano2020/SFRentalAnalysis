import { describe, expect, it } from 'vitest';
import { DEFAULT_BUDGET, parseBudget, serializeBudget } from './budget';

describe('parseBudget', () => {
  it('defaults max price and leaves beds undefined', () => {
    expect(parseBudget(new URLSearchParams(''))).toEqual({
      maxPrice: DEFAULT_BUDGET,
      beds: undefined,
    });
  });

  it('parses a positive max price and numeric beds', () => {
    expect(parseBudget(new URLSearchParams('max_price=4200&beds=2'))).toEqual({
      maxPrice: 4200,
      beds: 2,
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

  it('ignores out-of-range beds instead of leaving the select blank', () => {
    expect(parseBudget(new URLSearchParams('beds=99')).beds).toBeUndefined();
    expect(parseBudget(new URLSearchParams('beds=5')).beds).toBe(5);
  });
});

describe('serializeBudget', () => {
  it('sets max price and keeps beds=0 (studio)', () => {
    const out = serializeBudget(
      { maxPrice: 3000, beds: 0 },
      new URLSearchParams(),
    );
    expect(out.get('max_price')).toBe('3000');
    expect(out.get('beds')).toBe('0');
  });

  it('drops beds when cleared, leaves untouched keys intact', () => {
    const base = new URLSearchParams('max_price=3000&beds=1');
    const out = serializeBudget({ beds: undefined }, base);
    expect(out.get('beds')).toBeNull();
    expect(out.get('max_price')).toBe('3000');
  });
});
