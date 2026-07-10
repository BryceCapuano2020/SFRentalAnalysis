// Deterministic mock dataset — realistic SF rental figures. Seeded PRNG so
// output is stable across reloads (important for verification screenshots).

import type { Neighborhood } from '../types';

// Mulberry32 seeded PRNG.
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// name → baseline 1BR median rent ($/mo); other beds scale off this.
const HOODS: [string, number][] = [
  ['Mission District', 3400],
  ['SoMa', 3600],
  ['Marina', 4200],
  ['Nob Hill', 3500],
  ['Hayes Valley', 3900],
  ['Noe Valley', 4100],
  ['Pacific Heights', 4500],
  ['Richmond District', 2900],
  ['Sunset District', 2700],
  ['Bernal Heights', 3200],
  ['Castro', 3700],
  ['Russian Hill', 3800],
  ['Tenderloin', 2400],
  ['Financial District', 3900],
  ['Potrero Hill', 3500],
  ['Dogpatch', 3600],
];

export const NEIGHBORHOODS: Neighborhood[] = HOODS.map(([name], i) => ({
  id: i + 1,
  name,
}));

export const HOOD_BASE: Record<number, number> = Object.fromEntries(
  HOODS.map(([, base], i) => [i + 1, base]),
);

// bed multiplier off the 1BR baseline.
export const BED_MULT: Record<number, number> = {
  0: 0.72, // studio
  1: 1.0,
  2: 1.42,
  3: 1.9,
  4: 2.45,
  5: 2.9, // "5+" bucket price level
};

// Raw beds for synthetic listings — includes 5 and 6 (unbucketed) so mock
// aggregations exercise the backend's LEAST(beds,5) → "5+" collapse.
export const BEDS = [0, 1, 2, 3, 4, 5, 6];

// Mirrors the backend's beds_filter_sql RANGE predicate over the LEAST(beds,5)
// bucket: a listing matches when its bucket is within [min..max] (inclusive).
// Either bound undefined = unbounded on that side; both undefined = all. A max
// of 5 is the open "5+" top (beds >= 5 all bucket to 5).
export function matchesBeds(
  listingBeds: number | null | undefined,
  min: number | undefined,
  max: number | undefined,
): boolean {
  if (min === undefined && max === undefined) return true;
  if (listingBeds == null) return false;
  const b = Math.min(listingBeds, 5);
  return (min === undefined || b >= min) && (max === undefined || b <= max);
}

export function windowDays(w?: string): number {
  switch (w) {
    case '30d':
      return 30;
    case '180d':
      return 180;
    case '365d':
      return 365;
    default:
      return 90;
  }
}

export function isoDay(daysAgo: number): string {
  const d = new Date('2026-07-01T00:00:00Z');
  d.setUTCDate(d.getUTCDate() - daysAgo);
  return d.toISOString().slice(0, 10);
}

// median rent for a hood/bed with mild seasonal drift.
export function medianRent(
  hoodId: number,
  beds: number,
  dayOffset: number,
): number {
  const base = (HOOD_BASE[hoodId] ?? 3300) * (BED_MULT[beds] ?? 1);
  const drift = 1 + Math.sin(dayOffset / 45) * 0.02 - dayOffset * 0.00012;
  return Math.round(base * drift);
}
