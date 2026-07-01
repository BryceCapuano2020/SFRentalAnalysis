import { describe, expect, it } from 'vitest';
import { parseFilters, serializeFilters } from './filters';

describe('parseFilters', () => {
  it('defaults window to 90d and leaves hood/beds undefined', () => {
    const f = parseFilters(new URLSearchParams(''));
    expect(f).toEqual({ hood: undefined, beds: undefined, window: '90d' });
  });

  it('parses valid numeric hood/beds and a known window', () => {
    const f = parseFilters(new URLSearchParams('hood=4&beds=0&window=180d'));
    expect(f).toEqual({ hood: 4, beds: 0, window: '180d' });
  });

  it('ignores non-numeric hood/beds and unknown window', () => {
    const f = parseFilters(new URLSearchParams('hood=abc&beds=x&window=5y'));
    expect(f).toEqual({ hood: undefined, beds: undefined, window: '90d' });
  });
});

describe('serializeFilters', () => {
  it('sets provided keys and drops undefined ones', () => {
    const base = new URLSearchParams('hood=2&beds=1&window=90d');
    const out = serializeFilters({ hood: undefined, window: '30d' }, base);
    expect(out.get('hood')).toBeNull();
    expect(out.get('beds')).toBe('1'); // untouched
    expect(out.get('window')).toBe('30d');
  });

  it('keeps beds=0 (studio) rather than dropping it', () => {
    const out = serializeFilters({ beds: 0 }, new URLSearchParams());
    expect(out.get('beds')).toBe('0');
  });
});
