// Pure derivations for the Market Pulse section — kept side-effect-free so the
// band scale, amenity filtering and coverage labels are unit-testable.

import type { MarketAmenity, MarketBedsBucket } from '../api/types';

// Renter-facing bed labels for the rent ladder.
export function sizeLabel(bucket: Pick<MarketBedsBucket, 'beds' | 'label'>): string {
  if (bucket.label === '5+') return '5BR+';
  return bucket.beds === 0 ? 'Studio' : `${bucket.beds}BR`;
}

// Shared p10–p90 domain across all size buckets so bars are comparable at a
// glance (bigger sizes visibly extend right). Falls back to a unit span when
// the domain is degenerate (single value / empty) to avoid divide-by-zero.
export interface LadderScale {
  min: number;
  max: number;
  pos(v: number): number; // → percent [0,100] within the shared domain
}

export function ladderScale(buckets: MarketBedsBucket[]): LadderScale {
  const min = buckets.length ? Math.min(...buckets.map((b) => b.p10)) : 0;
  const max = buckets.length ? Math.max(...buckets.map((b) => b.p90)) : 1;
  const span = max - min || 1;
  return { min, max, pos: (v) => ((v - min) / span) * 100 };
}

export const AMENITY_LABELS: Record<string, string> = {
  pets_any: 'Pets OK',
  cat: 'Cat OK',
  dog: 'Dog OK',
  laundry_in_unit: 'In-unit laundry',
  parking: 'Parking',
  furnished: 'Furnished',
  no_smoking: 'No smoking',
};

export interface Premium {
  key: string;
  label: string;
  share: number;
  delta: number; // median with − median without, signed dollars
}

// Amenities worth pricing: enough coverage AND both medians present. Below the
// floor the share is too thin to trust a price gap — hide rather than mislead.
// Sorted by absolute premium, biggest signal first.
export function visiblePremiums(
  amenities: MarketAmenity[],
  floor = 0.1,
): Premium[] {
  return amenities
    .filter(
      (a) =>
        a.share >= floor &&
        a.median_price != null &&
        a.median_price_without != null,
    )
    .map((a) => ({
      key: a.key,
      label: AMENITY_LABELS[a.key] ?? a.key,
      share: a.share,
      delta: (a.median_price as number) - (a.median_price_without as number),
    }))
    .sort((x, y) => Math.abs(y.delta) - Math.abs(x.delta));
}

// Diverging-bar domain: scale every bar to the largest |premium| so lengths
// are comparable and the axis ends have a concrete dollar meaning. Falls
// back to $1 to avoid divide-by-zero when every visible delta is ~0.
export function premiumScale(rows: Premium[]): number {
  return Math.max(...rows.map((r) => Math.abs(r.delta)), 1);
}
