import { describe, expect, it } from 'vitest';
import { scamRateOption, trendOption } from './options';
import type { ScamRateResponse, TrendsResponse } from '../../api/types';

const trends: TrendsResponse = {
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

describe('trendOption', () => {
  it('emits p25 base, band and median series per bed (3 total)', () => {
    const opt = trendOption(trends);
    const series = opt.series as unknown[];
    expect(series.length).toBe(3);
  });

  it('band series height = p75 - p25', () => {
    const opt = trendOption(trends);
    const band = (opt.series as { name: string; data: number[] }[]).find((s) =>
      s.name.includes('band'),
    );
    expect(band?.data).toEqual([800, 770]);
  });

  it('hides median symbols with multiple points (clean line)', () => {
    const opt = trendOption(trends);
    const median = (opt.series as { name: string; showSymbol?: boolean }[]).find(
      (s) => s.name === '1 BR',
    );
    expect(median?.showSymbol).toBe(false);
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
