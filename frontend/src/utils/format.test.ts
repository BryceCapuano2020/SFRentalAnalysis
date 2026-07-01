import { describe, expect, it } from 'vitest';
import {
  bedsLabel,
  fmtDelta,
  fmtUsd,
  fmtUsd2,
  relativeTime,
} from './format';

describe('formatters', () => {
  it('fmtUsd rounds and adds thousands separators', () => {
    expect(fmtUsd(3499.6)).toBe('$3,500');
    expect(fmtUsd(null)).toBe('—');
  });

  it('fmtUsd2 keeps two decimals', () => {
    expect(fmtUsd2(4.5)).toBe('$4.50');
  });

  it('fmtDelta signs and percents', () => {
    expect(fmtDelta(0.032)).toBe('+3.2%');
    expect(fmtDelta(-0.05)).toBe('-5.0%');
    expect(fmtDelta(null)).toBe('—');
  });

  it('bedsLabel treats 0 as Studio', () => {
    expect(bedsLabel(0)).toBe('Studio');
    expect(bedsLabel(2)).toBe('2 BR');
  });

  it('relativeTime buckets minutes/hours', () => {
    const now = new Date('2026-07-01T12:00:00Z');
    expect(relativeTime('2026-07-01T11:53:00Z', now)).toBe('7 min ago');
    expect(relativeTime('2026-07-01T09:00:00Z', now)).toBe('3 hr ago');
  });
});
