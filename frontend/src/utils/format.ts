// Display formatters — shared across tables and charts.

import type { PriceCut } from '../api/types';

export const fmtUsd = (v: number | null | undefined): string =>
  v == null ? '—' : `$${Math.round(v).toLocaleString('en-US')}`;

export const fmtUsd2 = (v: number | null | undefined): string =>
  v == null ? '—' : `$${v.toFixed(2)}`;

export const fmtInt = (v: number | null | undefined): string =>
  v == null ? '—' : v.toLocaleString('en-US');

// Compact dollars for tight axes/band ends: "$2.2k", "$950". Uses U+2009 none.
export const fmtUsdK = (v: number | null | undefined): string => {
  if (v == null) return '—';
  return v >= 1000 ? `$${(v / 1000).toFixed(1)}k` : `$${Math.round(v)}`;
};

// Signed dollars with the U+2212 minus glyph: "+$120" / "−$120".
export const fmtSignedUsd = (v: number | null | undefined): string => {
  if (v == null) return '—';
  const abs = `$${Math.abs(Math.round(v)).toLocaleString('en-US')}`;
  return v < 0 ? `−${abs}` : `+${abs}`;
};

// Signed percent from a fraction with the U+2212 minus glyph: "−5%" / "+3%".
export const fmtSignedPct = (v: number | null | undefined, digits = 0): string => {
  if (v == null) return '—';
  const abs = (Math.abs(v) * 100).toFixed(digits);
  return `${v < 0 ? '−' : '+'}${abs}%`;
};

export const fmtPct = (v: number | null | undefined, digits = 1): string =>
  v == null ? '—' : `${(v * 100).toFixed(digits)}%`;

// signed percentage for WoW-style deltas. Uses the U+2212 minus glyph; bare 0%.
export const fmtDelta = (v: number | null | undefined): string => {
  if (v == null) return '—';
  const abs = (Math.abs(v) * 100).toFixed(1);
  const sign = v > 0 ? '+' : v < 0 ? '−' : '';
  return `${sign}${abs}%`;
};

// Fair-price gauge: signed whole-percent vs the neighborhood×beds comp median.
// Uses the U+2212 minus glyph; bare 0% (matches fmtDelta's zero handling).
export const fmtVsMarket = (v: number | null | undefined): string => {
  if (v == null) return '—';
  const abs = Math.abs(Math.round(v * 100));
  const sign = abs === 0 ? '' : v < 0 ? '−' : '+';
  return `${sign}${abs}%`;
};

// Column color: muted red when notably over market (>= +10%, a caution flag),
// ink otherwise. Below-market renders as plain ink — no discount endorsement.
export const vsMarketClass = (v: number | null | undefined): string => {
  if (v == null) return '';
  if (v >= 0.1) return 'vs-over';
  return '';
};

// Price-cut cell: pine "−$150 (−4%)" for a drop, em-dash otherwise. Uses the
// U+2212 minus glyph to match the report theme's signed numerals.
export const fmtPriceCut = (c: PriceCut | null | undefined): string => {
  if (c == null) return '—';
  const dollars = fmtUsd(Math.abs(c.amount)); // "$150"
  const pct = Math.abs(Math.round(c.pct * 100));
  return `−${dollars} (−${pct}%)`;
};

export const bedsLabel = (b: number | null | undefined): string => {
  if (b == null) return '—';
  if (b === 0) return 'Studio';
  return b >= 5 ? '5+ BR' : `${b} BR`;
};

// Human label for a bedroom RANGE (min..max, inclusive; 5 = "5+" open top).
// Both unset → "all sizes"; equal bounds → the single label; a max of 5 reads
// as an open top ("2+ BR"). e.g. (1,3)→"1–3 BR", (0,1)→"Studio–1 BR".
export const bedsRangeLabel = (
  min: number | null | undefined,
  max: number | null | undefined,
): string => {
  if (min == null && max == null) return 'all sizes';
  if (min != null && max != null) {
    if (min === max) return bedsLabel(min);
    if (max >= 5) return `${min}+ BR`;
    return `${min === 0 ? 'Studio' : min}–${bedsLabel(max)}`;
  }
  if (min != null) return `${min === 0 ? 'Studio' : min}+ BR`;
  return `up to ${bedsLabel(max)}`;
};

export function relativeTime(iso: string, now: Date = new Date()): string {
  const diffMs = now.getTime() - new Date(iso).getTime();
  // Floor throughout: elapsed time reads as "≥ N", never rounds up (91 min → 1 hr).
  const min = Math.floor(diffMs / 60000);
  if (min < 1) return 'just now';
  if (min < 60) return `${min} min ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr} hr ago`;
  const days = Math.floor(hr / 24);
  return `${days}d ago`;
};

export const fmtDate = (iso: string | null | undefined): string =>
  iso ? new Date(iso).toISOString().slice(0, 10) : '—';

// Whole days from an ISO timestamp to now (clamped at 0) — total time on market.
export const daysSince = (iso: string, now: Date = new Date()): number =>
  Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 86400000));

// Canonical concession label → short uppercase badge text (backend/concessions.py).
const CONCESSION_LABELS: Record<string, string> = {
  month_free: '1 MO FREE',
  no_deposit: 'NO DEPOSIT',
  reduced_deposit: 'LOW DEPOSIT',
  move_in_special: 'MOVE-IN SPECIAL',
  dollars_off: '$ OFF',
};

export const concessionLabel = (c: string): string =>
  CONCESSION_LABELS[c] ?? c.replace(/_/g, ' ').toUpperCase();
