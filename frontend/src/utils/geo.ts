// Pure geo transforms for the map view: API payloads → MapLibre GeoJSON sources
// and the choropleth rent domain. Kept side-effect free so they're unit-tested.

import type { FeatureCollection, Point } from 'geojson';
import type { GeoListing, HoodCollection } from '../api/types';

export interface RentScale {
  min: number;
  max: number;
}

// Active listings → point FeatureCollection ([lng, lat] per the GeoJSON spec).
// Reposts often share exact coordinates; clicks only surface the topmost marker,
// so stacked points are spread onto a deterministic ring — each keeps its own
// clickable surface and stays put across refetches.
export function listingsToGeoJSON(
  listings: GeoListing[],
): FeatureCollection<Point, GeoListing> {
  const counts = new Map<string, number>();
  for (const l of listings) {
    const k = `${l.lng},${l.lat}`;
    counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  return {
    type: 'FeatureCollection',
    features: listings.map((l) => ({
      type: 'Feature',
      geometry: {
        type: 'Point',
        coordinates:
          (counts.get(`${l.lng},${l.lat}`) ?? 0) > 1
            ? jitter(l)
            : [l.lng, l.lat],
      },
      properties: l,
    })),
  };
}

const JITTER_DEG = 0.0001; // ~11m at SF latitude — enough to separate markers.

// Deterministic ±JITTER_DEG offset on a ring, angle keyed on cl_post_id so
// colliding reposts fan out to distinct, stable positions.
function jitter(l: GeoListing): [number, number] {
  const angle = (hash(l.cl_post_id) / 0xffffffff) * 2 * Math.PI;
  return [l.lng + Math.cos(angle) * JITTER_DEG, l.lat + Math.sin(angle) * JITTER_DEG];
}

// 32-bit integer hash (mix + avalanche) for a stable per-id angle.
function hash(n: number): number {
  let h = n | 0;
  h = Math.imul(h ^ (h >>> 16), 0x45d9f3b);
  h = Math.imul(h ^ (h >>> 16), 0x45d9f3b);
  return (h ^ (h >>> 16)) >>> 0;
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
