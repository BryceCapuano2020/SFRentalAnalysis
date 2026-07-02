// Pure geo transforms for the map view: API payloads → MapLibre GeoJSON sources
// and the choropleth rent domain. Kept side-effect free so they're unit-tested.

import type { FeatureCollection, Point } from 'geojson';
import type { GeoListing, HoodCollection } from '../api/types';

export interface RentScale {
  min: number;
  max: number;
}

// Active listings → point FeatureCollection ([lng, lat] per the GeoJSON spec).
export function listingsToGeoJSON(
  listings: GeoListing[],
): FeatureCollection<Point, GeoListing> {
  return {
    type: 'FeatureCollection',
    features: listings.map((l) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [l.lng, l.lat] },
      properties: l,
    })),
  };
}

// min/max median rent across neighborhoods (nulls skipped) → choropleth domain.
export function rentScale(fc: HoodCollection | undefined): RentScale | null {
  if (!fc) return null;
  const rents = fc.features
    .map((f) => f.properties.median_rent)
    .filter((r): r is number => r != null);
  if (rents.length === 0) return null;
  return { min: Math.min(...rents), max: Math.max(...rents) };
}
