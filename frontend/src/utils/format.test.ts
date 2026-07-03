import { describe, expect, it } from 'vitest';
import {
  bedsLabel,
  fmtDelta,
  fmtPriceCut,
  fmtUsd,
  fmtUsd2,
  fmtVsMarket,
  relativeTime,
  vsMarketClass,
} from './format';

describe('formatters', () => {
  it('fmtUsd rounds and adds thousands separators', () => {
    expect(fmtUsd(3499.6)).toBe('$3,500');
    expect(fmtUsd(null)).toBe('—');
  });

  it('fmtUsd2 keeps two decimals', () => {
    expect(fmtUsd2(4.5)).toBe('$4.50');
  });

  it('fmtDelta signs and percents with the U+2212 minus glyph', () => {
    expect(fmtDelta(0.032)).toBe('+3.2%');
    expect(fmtDelta(-0.05)).toBe('−5.0%');
    expect(fmtDelta(0)).toBe('0.0%');
    expect(fmtDelta(null)).toBe('—');
  });

  it('fmtVsMarket signs whole percents with U+2212, bare 0%, em-dash on null', () => {
    expect(fmtVsMarket(-0.12)).toBe('−12%');
    expect(fmtVsMarket(0.1)).toBe('+10%');
    expect(fmtVsMarket(0)).toBe('0%');
    expect(fmtVsMarket(null)).toBe('—');
  });

  it('fmtPriceCut renders a signed pine value, em-dash on null', () => {
    expect(fmtPriceCut({ amount: -150, pct: -0.04, since: '2026-07-01' })).toBe(
      '−$150 (−4%)',
    );
    expect(fmtPriceCut(null)).toBe('—');
  });

  it('vsMarketClass colors by threshold', () => {
    expect(vsMarketClass(-0.06)).toBe('vs-good'); // discount
    expect(vsMarketClass(-0.05)).toBe('vs-good'); // boundary inclusive
    expect(vsMarketClass(-0.02)).toBe(''); // within ±5% → ink
    expect(vsMarketClass(0.04)).toBe(''); // within ±5% → ink
    expect(vsMarketClass(0.1)).toBe('vs-over'); // boundary inclusive
    expect(vsMarketClass(0.15)).toBe('vs-over'); // over market
    expect(vsMarketClass(null)).toBe('');
  });

  it('bedsLabel treats 0 as Studio', () => {
    expect(bedsLabel(0)).toBe('Studio');
    expect(bedsLabel(2)).toBe('2 BR');
  });

  it('relativeTime buckets minutes/hours/days with floor semantics', () => {
    const now = new Date('2026-07-01T12:00:00Z');
    expect(relativeTime('2026-07-01T11:53:00Z', now)).toBe('7 min ago');
    expect(relativeTime('2026-07-01T09:00:00Z', now)).toBe('3 hr ago');
    // 91 minutes floors to 1 hr, never rounds up to 2.
    expect(relativeTime('2026-07-01T10:29:00Z', now)).toBe('1 hr ago');
    // 47 hours floors to 1 day.
    expect(relativeTime('2026-06-29T13:00:00Z', now)).toBe('1d ago');
    expect(relativeTime('2026-07-01T11:59:40Z', now)).toBe('just now');
  });
});
