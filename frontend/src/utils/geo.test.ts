import { describe, expect, it } from 'vitest';
import { listingsToGeoJSON, rentScale } from './geo';
import type { GeoListing, HoodCollection } from '../api/types';

const listing = (over: Partial<GeoListing>): GeoListing => ({
  cl_post_id: 1,
  lat: 37.76,
  lng: -122.44,
  price: 3000,
  beds: 1,
  title: 'Flat',
  url: 'https://cl/1',
  ...over,
});

describe('listingsToGeoJSON', () => {
  it('maps rows to [lng, lat] point features carrying the row as props', () => {
    const fc = listingsToGeoJSON([listing({ cl_post_id: 7, lat: 37.7, lng: -122.4 })]);
    expect(fc.type).toBe('FeatureCollection');
    expect(fc.features).toHaveLength(1);
    const f = fc.features[0];
    expect(f.geometry.coordinates).toEqual([-122.4, 37.7]); // lng, lat order
    expect(f.properties.cl_post_id).toBe(7);
  });

  it('yields an empty collection for no listings', () => {
    expect(listingsToGeoJSON([]).features).toEqual([]);
  });

  it('leaves unique coordinates untouched', () => {
    const fc = listingsToGeoJSON([
      listing({ cl_post_id: 1, lat: 37.7, lng: -122.4 }),
      listing({ cl_post_id: 2, lat: 37.8, lng: -122.5 }),
    ]);
    expect(fc.features[0].geometry.coordinates).toEqual([-122.4, 37.7]);
    expect(fc.features[1].geometry.coordinates).toEqual([-122.5, 37.8]);
  });

  it('jitters colliding coordinates into distinct, deterministic points', () => {
    const stacked = [
      listing({ cl_post_id: 10, lat: 37.76, lng: -122.44 }),
      listing({ cl_post_id: 20, lat: 37.76, lng: -122.44 }),
    ];
    const a = listingsToGeoJSON(stacked).features.map((f) => f.geometry.coordinates);
    // Both moved off the shared point, and apart from each other.
    expect(a[0]).not.toEqual([-122.44, 37.76]);
    expect(a[1]).not.toEqual([-122.44, 37.76]);
    expect(a[0]).not.toEqual(a[1]);
    // Small offset (~ring radius).
    expect(Math.hypot(a[0][0] + 122.44, a[0][1] - 37.76)).toBeCloseTo(0.0001, 6);
    // Deterministic per id across refetches (reversed input → reversed output).
    const b = listingsToGeoJSON([stacked[1], stacked[0]]).features.map(
      (f) => f.geometry.coordinates,
    );
    expect(b[0]).toEqual(a[1]); // id 20 lands in the same spot regardless of order
    expect(b[1]).toEqual(a[0]);
  });
});

const hoods = (rents: (number | null)[]): HoodCollection => ({
  type: 'FeatureCollection',
  features: rents.map((median_rent, i) => ({
    type: 'Feature',
    id: i,
    geometry: { type: 'Point', coordinates: [0, 0] },
    properties: { id: i, name: `N${i}`, median_rent, inventory: 0 },
  })),
});

describe('rentScale', () => {
  it('returns min/max ignoring null rents', () => {
    expect(rentScale(hoods([3000, null, 5000, 2000]))).toEqual({ min: 2000, max: 5000 });
  });

  it('returns null when no neighborhood has a rent', () => {
    expect(rentScale(hoods([null, null]))).toBeNull();
    expect(rentScale(undefined)).toBeNull();
  });
});
