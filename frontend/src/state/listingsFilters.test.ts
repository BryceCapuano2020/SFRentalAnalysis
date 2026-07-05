import { describe, expect, it } from 'vitest';
import {
  filterGuard,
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
