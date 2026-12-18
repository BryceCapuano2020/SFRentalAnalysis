import type { FeatureCollection, MultiPolygon } from 'geojson';
import type { Neighborhood } from '../types';
import hoodShapes from './sf-hoods.json';
import snapshot from './snapshot.json';

export interface SnapshotRow {
  id: number;
  h: number;
  b: number;
  ba: number | null;
  sq: number | null;
  p: number;
  p0: number;
  cut: string | null;
  post: string;
  seen: string;
  gone: string | null;
  rep: number;
  rep0: string | null;
  con: string[];
  lau: string | null;
  par: string | null;
  ht: string | null;
  cat: boolean;
  dog: boolean;
  ns: boolean;
}

export interface SnapshotRejection {
  day: string;
  stage: string;
  code: string;
  n: number;
}

export const SNAPSHOT = snapshot as unknown as {
  asOf: string;
  rows: SnapshotRow[];
  rejected: SnapshotRejection[];
  run: Record<string, number>;
  hiddenTotal: number;
  acceptedTotal: number;
  exonerated: number;
};

export const HOOD_SHAPES = hoodShapes as unknown as FeatureCollection<
  MultiPolygon,
  { id: number; name: string }
>;

export const bucketOf = (beds: number): number => Math.min(beds, 5);

const MIN_BUCKET_ROWS = 5;
const rowsPerBucket = new Map<number, number>();
for (const r of SNAPSHOT.rows.filter((row) => row.gone === null))
  rowsPerBucket.set(bucketOf(r.b), (rowsPerBucket.get(bucketOf(r.b)) ?? 0) + 1);

export const BEDS = [0, 1, 2, 3, 4, 5].filter(
  (b) => (rowsPerBucket.get(b) ?? 0) >= MIN_BUCKET_ROWS,
);

export const ROWS = SNAPSHOT.rows.filter((r) => BEDS.includes(bucketOf(r.b)));

export const MIN_HOOD_ACTIVE = 5;
const MIN_HOOD_ROWS = 30;
const rowsPerHood = new Map<number, number>();
for (const r of ROWS) rowsPerHood.set(r.h, (rowsPerHood.get(r.h) ?? 0) + 1);

export const NEIGHBORHOODS: Neighborhood[] = HOOD_SHAPES.features
  .filter((f) => (rowsPerHood.get(f.properties.id) ?? 0) >= MIN_HOOD_ROWS)
  .map((f) => ({ id: f.properties.id, name: f.properties.name }));

export const MARKET_MIX: Record<number, number> = { 0: 0.09, 1: 0.33, 2: 0.4, 3: 0.16, 4: 0.02 };

const mixGroup = (beds: number): number => Math.min(beds, 4);

export function weightedMedian(items: { price: number; beds: number }[]): number | null {
  if (!items.length) return null;
  const perGroup = new Map<number, number>();
  for (const i of items) perGroup.set(mixGroup(i.beds), (perGroup.get(mixGroup(i.beds)) ?? 0) + 1);
  const weighted = items
    .map((i) => ({ price: i.price, w: MARKET_MIX[mixGroup(i.beds)] / perGroup.get(mixGroup(i.beds))! }))
    .sort((a, b) => a.price - b.price);
  const half = weighted.reduce((t, i) => t + i.w, 0) / 2;
  let acc = 0;
  for (const i of weighted) {
    acc += i.w;
    if (acc >= half) return i.price;
  }
  return null;
}

export const DAY_MS = 86400000;
export const AS_OF = new Date(SNAPSHOT.asOf);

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
  return new Date(AS_OF.getTime() - daysAgo * DAY_MS).toISOString().slice(0, 10);
}

export function median(vals: (number | null)[]): number | null {
  const xs = vals.filter((v): v is number => v != null).sort((a, b) => a - b);
  if (!xs.length) return null;
  const m = Math.floor(xs.length / 2);
  return Math.round(xs.length % 2 ? xs[m] : (xs[m - 1] + xs[m]) / 2);
}

export function pctl(sorted: number[], q: number): number {
  if (!sorted.length) return 0;
  const idx = (sorted.length - 1) * q;
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  return Math.round(sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo));
}
