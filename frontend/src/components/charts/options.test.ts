import { describe, expect, it } from 'vitest';
import {
  budgetHoodOption,
  scamRateOption,
  supplyOption,
  trendOption,
} from './options';
import type {
  BudgetResponse,
  MarketSupplyPoint,
  ScamRateResponse,
  TrendsResponse,
} from '../../api/types';

const budget = (over: Partial<BudgetResponse> = {}): BudgetResponse => ({
  max_price: 3500,
  beds: null,
  total_active: 100,
  affordable: 40,
  affordable_pct: 0.4,
  neighborhoods: [
    { neighborhood_id: 1, name: 'Sunset', affordable: 9, total: 10, pct: 0.9 },
    { neighborhood_id: 2, name: 'Mission', affordable: 5, total: 10, pct: 0.5 },
    { neighborhood_id: 3, name: 'Marina', affordable: 1, total: 10, pct: 0.1 },
  ],
  beds_mix: [{ beds: 1, count: 20 }],
  median_sqft_affordable: 600,
  median_sqft_overall: 720,
  ...over,
});

// 3 points = a real (non-sparse) series: enough to draw a trend line/band.
const trends: TrendsResponse = {
  series: [
    {
      beds: 1,
      points: [
        { day: '2026-06-01', p25: 3000, median: 3400, p75: 3800, n: 12 },
        { day: '2026-06-02', p25: 3050, median: 3450, p75: 3820, n: 9 },
        { day: '2026-06-03', p25: 3060, median: 3470, p75: 3830, n: 11 },
      ],
    },
  ],
};

describe('trendOption', () => {
  it('emits p25 base, band and median series per bed (3), plus the volume overlay bar (4 total)', () => {
    const opt = trendOption(trends);
    const series = opt.series as unknown[];
    expect(series.length).toBe(4);
  });

  it('band series height = p75 - p25', () => {
    const opt = trendOption(trends);
    const band = (opt.series as { name: string; data: number[] }[]).find((s) =>
      s.name.includes('band'),
    );
    expect(band?.data).toEqual([800, 770, 770]);
  });

  it('hides median symbols and draws the connecting line/band with >=3 points', () => {
    const opt = trendOption(trends);
    const series = opt.series as {
      name: string;
      showSymbol?: boolean;
      lineStyle?: { opacity?: number };
      areaStyle?: { opacity?: number };
    }[];
    const median = series.find((s) => s.name === '1 BR');
    expect(median?.showSymbol).toBe(false);
    expect(median?.lineStyle?.opacity).toBeUndefined();
    const band = series.find((s) => s.name.includes('band'));
    expect(band?.areaStyle?.opacity).toBe(0.1);
  });

  it('shows median symbols for a single-point (first-scrape) series', () => {
    const single: TrendsResponse = {
      series: [
        { beds: 1, points: [{ day: '2026-07-02', p25: 3000, median: 3400, p75: 3800, n: 12 }] },
      ],
    };
    const opt = trendOption(single);
    const median = (opt.series as { name: string; showSymbol?: boolean }[]).find(
      (s) => s.name === '1 BR',
    );
    expect(median?.showSymbol).toBe(true);
  });

  it('renders a 2-point series as discrete markers, not a connecting line', () => {
    // 2 points: sparse (not single-day), can't support a trend line/band.
    const sparse: TrendsResponse = {
      series: [
        {
          beds: 1,
          points: [
            { day: '2026-06-01', p25: 3000, median: 3400, p75: 3800, n: 12 },
            { day: '2026-06-02', p25: 3050, median: 3450, p75: 3820, n: 9 },
          ],
        },
      ],
    };
    const opt = trendOption(sparse);
    const series = opt.series as {
      name: string;
      showSymbol?: boolean;
      lineStyle?: { opacity?: number };
      areaStyle?: { opacity?: number };
    }[];
    const median = series.find((s) => s.name === '1 BR');
    expect(median?.showSymbol).toBe(true);
    expect(median?.lineStyle?.opacity).toBe(0); // no connect-the-dots line
    const band = series.find((s) => s.name.includes('band'));
    expect(band?.areaStyle?.opacity).toBe(0); // no shaded trapezoid either
  });

  it('drops a 0-point series entirely (no phantom line or legend entry)', () => {
    const withEmpty: TrendsResponse = {
      series: [{ beds: 0, points: [] }, ...trends.series],
    };
    const opt = trendOption(withEmpty);
    const series = opt.series as { name: string }[];
    expect(series.some((s) => s.name.startsWith('Studio'))).toBe(false);
    expect((opt.legend as { data: string[] }).data).toEqual(['1 BR']);
  });

  it('puts the volume overlay bar on a secondary y-axis', () => {
    const opt = trendOption(trends);
    const series = opt.series as { type: string; yAxisIndex?: number }[];
    const bar = series.find((s) => s.type === 'bar');
    expect(bar).toBeDefined();
    expect(bar?.yAxisIndex).toBe(1);
  });

  it('hides the secondary volume axis with a positive numeric max', () => {
    const opt = trendOption(trends);
    const yAxis = opt.yAxis as { show?: boolean; max?: number }[];
    expect(yAxis.length).toBe(2);
    expect(yAxis[1].show).toBe(false);
    expect(typeof yAxis[1].max).toBe('number');
    expect(yAxis[1].max as number).toBeGreaterThan(0);
  });

  it('aggregates the overlay bar as the per-day sum of n across series, and unions the day axis', () => {
    // Two bed series with only partially overlapping days — proves both the
    // sorted-union x-axis and the cross-series per-day sum of `n`.
    const twoSeries: TrendsResponse = {
      series: [
        {
          beds: 0,
          points: [
            { day: '2026-06-01', p25: 2000, median: 2200, p75: 2400, n: 5 },
            { day: '2026-06-03', p25: 2050, median: 2250, p75: 2450, n: 4 },
          ],
        },
        {
          beds: 1,
          points: [
            { day: '2026-06-02', p25: 3000, median: 3400, p75: 3800, n: 12 },
            { day: '2026-06-03', p25: 3060, median: 3470, p75: 3830, n: 11 },
          ],
        },
      ],
    };
    const opt = trendOption(twoSeries);
    expect((opt.xAxis as { data: string[] }).data).toEqual([
      '2026-06-01',
      '2026-06-02',
      '2026-06-03',
    ]);
    const series = opt.series as { type: string; yAxisIndex?: number; data: number[] }[];
    const bar = series.find((s) => s.type === 'bar' && s.yAxisIndex === 1);
    // 06-01: studio only (5); 06-02: 1BR only (12); 06-03: studio + 1BR (4+11=15).
    expect(bar?.data).toEqual([5, 12, 15]);
  });
});

describe('scamRateOption', () => {
  it('puts the rate line on a secondary y-axis', () => {
    const res: ScamRateResponse = {
      points: [
        { day: '2026-06-01', rejected_rule: 4, rejected_llm: 2, accepted: 90, scam_rate: 0.06 },
      ],
      overall_rate: 0.06,
    };
    const opt = scamRateOption(res);
    const line = (opt.series as { type: string; yAxisIndex?: number }[]).find(
      (s) => s.type === 'line',
    );
    expect(line?.yAxisIndex).toBe(1);
  });

  it('shows the rate-line symbol when only one day exists', () => {
    const res: ScamRateResponse = {
      points: [
        { day: '2026-07-02', rejected_rule: 0, rejected_llm: 6, accepted: 277, scam_rate: 0.0212 },
      ],
      overall_rate: 0.0212,
    };
    const opt = scamRateOption(res);
    const line = (opt.series as { type: string; showSymbol?: boolean }[]).find(
      (s) => s.type === 'line',
    );
    expect(line?.showSymbol).toBe(true);
  });
});

describe('supplyOption', () => {
  const supply: MarketSupplyPoint[] = [
    { day: '2026-06-30', new_count: 12, delisted_count: 5 },
    { day: '2026-07-01', new_count: 20, delisted_count: 8 },
  ];

  it('diverges delistings below the axis, new above', () => {
    const opt = supplyOption(supply);
    const series = opt.series as { name: string; data: number[] }[];
    const nw = series.find((s) => s.name === 'New');
    const del = series.find((s) => s.name === 'Delisted');
    expect(nw?.data).toEqual([12, 20]);
    expect(del?.data).toEqual([-5, -8]);
  });

  it('labels the x-axis MM-DD', () => {
    const opt = supplyOption(supply);
    expect((opt.xAxis as { data: string[] }).data).toEqual(['06-30', '07-01']);
  });
});

describe('budgetHoodOption', () => {
  it('puts the most-affordable hood on top (reversed for ECharts y-axis)', () => {
    const opt = budgetHoodOption(budget());
    const cats = (opt.yAxis as { data: string[] }).data;
    expect(cats[cats.length - 1]).toBe('Sunset'); // #1 renders topmost
    expect(cats[0]).toBe('Marina');
  });

  it('caps the bar list at topN', () => {
    const many = Array.from({ length: 20 }, (_, i) => ({
      neighborhood_id: i,
      name: `H${i}`,
      affordable: 20 - i,
      total: 20,
      pct: (20 - i) / 20,
    }));
    const opt = budgetHoodOption(budget({ neighborhoods: many }), 15);
    expect((opt.yAxis as { data: string[] }).data.length).toBe(15);
  });
});
