import { describe, expect, it } from 'vitest';
import {
  filterGuard,
  hasNonLeverageFilter,
  parseListingFilters,
  serializeListingFilters,
  toApiFilter,
  type ListingFilters,
} from './listingsFilters';

const BASE: ListingFilters = {
  minPrice: '',
  maxPrice: '',
  concession: false,
  value: false,
  drops: false,
  new24: false,
  stale: false,
  reposted: false,
  pets: false,
  laundry: false,
  parking: false,
  leverage: false,
  sortKey: 'posted',
  sortDesc: true,
  page: 1,
};

describe('listing filter URL round-trip', () => {
  it('preserves a fully-populated filter through serialize → parse', () => {
    const f: ListingFilters = {
      ...BASE,
      hood: 4,
      beds: 0, // studio must survive
      minPrice: '2000',
      maxPrice: '4500',
      concession: true,
      value: true,
      drops: true,
      reposted: true,
      pets: true,
      laundry: true,
      parking: true,
      leverage: true,
      housingType: 'condo',
      sortKey: 'price',
      sortDesc: false,
      page: 3,
    };
    expect(parseListingFilters(serializeListingFilters(f))).toEqual(f);
  });

  it('defaults to an empty filter and omits default sort/page from the URL', () => {
    expect(parseListingFilters(new URLSearchParams(''))).toEqual(BASE);
    expect(serializeListingFilters(BASE).toString()).toBe('');
  });

  it('ignores malformed hood/beds/price/housing-type/sort values', () => {
    const f = parseListingFilters(
      new URLSearchParams('hood=x&beds=y&min=abc&htype=castle&sort=bogus'),
    );
    expect(f.hood).toBeUndefined();
    expect(f.beds).toBeUndefined();
    expect(f.minPrice).toBe('');
    expect(f.housingType).toBeUndefined();
    expect(f.sortKey).toBe('posted');
  });

  it('maps UI state onto the API contract', () => {
    const api = toApiFilter({ ...BASE, stale: true, laundry: true, pets: true });
    expect(api.min_dom).toBe(30);
    expect(api.laundry_in_unit).toBe(true);
    expect(api.pets).toBe('any');
    expect(api.sort).toBe('-posted');
  });

  it('round-trips and maps the strong-leverage chip', () => {
    expect(serializeListingFilters({ ...BASE, leverage: true }).get('lev')).toBe(
      'strong',
    );
    expect(parseListingFilters(new URLSearchParams('lev=strong')).leverage).toBe(
      true,
    );
    // Unknown/moderate value doesn't activate the strong-only chip.
    expect(parseListingFilters(new URLSearchParams('lev=moderate')).leverage).toBe(
      false,
    );
    expect(toApiFilter({ ...BASE, leverage: true }).leverage).toBe('strong');
    expect(toApiFilter(BASE).leverage).toBeUndefined();
  });

  it('round-trips the one-directional leverage sort as sort=lev', () => {
    const f: ListingFilters = { ...BASE, sortKey: 'lev', sortDesc: true };
    const qs = serializeListingFilters(f);
    expect(qs.get('sort')).toBe('lev');
    expect(qs.get('dir')).toBeNull(); // no descending variant → never emits dir
    expect(parseListingFilters(qs)).toEqual(f);
    // `dir` in the URL can't flip leverage off its strong-first order.
    expect(parseListingFilters(new URLSearchParams('sort=lev&dir=asc')).sortDesc).toBe(
      true,
    );
    expect(toApiFilter(f).sort).toBe('lev');
  });
});

describe('hasNonLeverageFilter', () => {
  it('is false when only the leverage chip is set', () => {
    expect(hasNonLeverageFilter({ ...BASE, leverage: true })).toBe(false);
  });

  it('detects a stacked hood/beds/price/chip filter', () => {
    expect(hasNonLeverageFilter({ ...BASE, hood: 4 })).toBe(true);
    expect(hasNonLeverageFilter({ ...BASE, beds: 0 })).toBe(true); // studio counts
    expect(hasNonLeverageFilter({ ...BASE, minPrice: '2000' })).toBe(true);
    expect(hasNonLeverageFilter({ ...BASE, stale: true })).toBe(true);
    expect(hasNonLeverageFilter({ ...BASE, housingType: 'condo' })).toBe(true);
  });
});

describe('filterGuard', () => {
  it('flags the New 24h + 30+ days contradiction', () => {
    expect(filterGuard({ ...BASE, new24: true, stale: true })).toBe('exclusive');
  });

  it('flags an inverted price range only when both bounds are set', () => {
    expect(filterGuard({ ...BASE, minPrice: '5000', maxPrice: '2000' })).toBe(
      'inverted',
    );
    expect(filterGuard({ ...BASE, minPrice: '5000' })).toBeNull();
    expect(filterGuard({ ...BASE, minPrice: '2000', maxPrice: '5000' })).toBeNull();
  });

  it('returns null when nothing contradicts', () => {
    expect(filterGuard(BASE)).toBeNull();
  });
});
