import { describe, expect, it } from 'vitest';
import { ladderScale, premiumScale, sizeLabel, visiblePremiums } from './market';
import { fmtSignedPct, fmtSignedUsd, fmtUsdK } from './format';
import type { MarketAmenity, MarketBedsBucket } from '../api/types';

const bucket = (over: Partial<MarketBedsBucket>): MarketBedsBucket => ({
  beds: 1,
  label: '1',
  count: 40,
  p10: 2000,
  p25: 2400,
  median: 2800,
  p75: 3200,
  p90: 3800,
  ...over,
});

const amenity = (over: Partial<MarketAmenity>): MarketAmenity => ({
  key: 'furnished',
  share: 0.3,
  median_price: 3200,
  median_price_without: 2800,
  ...over,
});

describe('sizeLabel', () => {
  it('maps buckets to renter labels', () => {
    expect(sizeLabel(bucket({ beds: 0, label: '0' }))).toBe('Studio');
    expect(sizeLabel(bucket({ beds: 2, label: '2' }))).toBe('2BR');
    expect(sizeLabel(bucket({ beds: 5, label: '5+' }))).toBe('5BR+');
  });
});

describe('ladderScale', () => {
  it('spans the global p10–p90 domain and positions within [0,100]', () => {
    const s = ladderScale([
      bucket({ p10: 2000, p90: 4000 }),
      bucket({ beds: 2, p10: 3000, p90: 6000 }),
    ]);
    expect(s.min).toBe(2000);
    expect(s.max).toBe(6000);
    expect(s.pos(2000)).toBe(0);
    expect(s.pos(6000)).toBe(100);
    expect(s.pos(4000)).toBe(50);
  });

  it('avoids divide-by-zero on a degenerate domain', () => {
    const s = ladderScale([bucket({ p10: 3000, p90: 3000 })]);
    expect(Number.isFinite(s.pos(3000))).toBe(true);
  });
});

describe('visiblePremiums', () => {
  it('hides keys below the coverage floor or missing a median', () => {
    const rows = visiblePremiums([
      amenity({ key: 'furnished', share: 0.3 }),
      amenity({ key: 'parking', share: 0.05 }), // below floor → hidden
      amenity({ key: 'dog', share: 0.4, median_price: null }), // no gap → hidden
    ]);
    expect(rows.map((r) => r.key)).toEqual(['furnished']);
  });

  it('computes signed deltas and sorts by absolute magnitude', () => {
    const rows = visiblePremiums([
      amenity({ key: 'no_smoking', median_price: 2850, median_price_without: 2800 }),
      amenity({ key: 'furnished', median_price: 3300, median_price_without: 2800 }),
      amenity({ key: 'pets_any', median_price: 2700, median_price_without: 2800 }),
    ]);
    expect(rows.map((r) => r.key)).toEqual(['furnished', 'pets_any', 'no_smoking']);
    expect(rows[0].delta).toBe(500);
    expect(rows[1].delta).toBe(-100);
  });
});

describe('premiumScale', () => {
  it('is the largest absolute delta, so the axis ends match the longest bar', () => {
    const rows = visiblePremiums([
      amenity({ key: 'furnished', median_price: 3300, median_price_without: 2800 }), // +500
      amenity({ key: 'pets_any', median_price: 2700, median_price_without: 2800 }), // -100
    ]);
    expect(premiumScale(rows)).toBe(500);
  });

  it('avoids divide-by-zero when there are no visible rows', () => {
    expect(premiumScale([])).toBe(1);
  });
});

describe('market formatters', () => {
  it('fmtUsdK is compact past $1k', () => {
    expect(fmtUsdK(2800)).toBe('$2.8k');
    expect(fmtUsdK(950)).toBe('$950');
    expect(fmtUsdK(null)).toBe('—');
  });

  it('fmtSignedUsd signs with the U+2212 minus glyph', () => {
    expect(fmtSignedUsd(120)).toBe('+$120');
    expect(fmtSignedUsd(-120)).toBe('−$120');
  });

  it('fmtSignedPct signs a fraction', () => {
    expect(fmtSignedPct(-0.05)).toBe('−5%');
    expect(fmtSignedPct(0.03)).toBe('+3%');
    expect(fmtSignedPct(null)).toBe('—');
  });
});
