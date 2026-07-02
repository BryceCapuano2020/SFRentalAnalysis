// Pure response → EChartsOption transforms. Kept side-effect-free for unit tests.

import type { EChartsOption } from 'echarts';
import type {
  DistributionResponse,
  InventoryResponse,
  ScamRateResponse,
  TrendsResponse,
  VelocityResponse,
} from '../../api/types';
import { PALETTE } from '../Chart';
import { bedsLabel, fmtUsd } from '../../utils/format';

// Keeps single-category bars from ballooning to full plot width (e.g. one day
// of scrape data, or a hood/bed filter with a single bucket).
const BAR_MAX_WIDTH = 44;

// Trend: one median line per bed series + a shaded p25–p75 band per series.
// Band drawn as transparent base + stacked (p75-p25) area.
export function trendOption(res: TrendsResponse): EChartsOption {
  const days = res.series[0]?.points.map((p) => p.day) ?? [];
  // With a single day (first-scrape state) lines have no segment to draw, so
  // surface each median as a visible point instead of an invisible line.
  const single = days.length < 2;
  const series: EChartsOption['series'] = [];
  res.series.forEach((s, i) => {
    const color = PALETTE[i % PALETTE.length];
    const stackId = `band-${s.beds}`;
    series.push(
      {
        name: `${bedsLabel(s.beds)} p25`,
        type: 'line',
        stack: stackId,
        data: s.points.map((p) => p.p25),
        lineStyle: { opacity: 0 },
        symbol: 'none',
        silent: true,
        legendHoverLink: false,
      },
      {
        name: `${bedsLabel(s.beds)} band`,
        type: 'line',
        stack: stackId,
        data: s.points.map((p) => p.p75 - p.p25),
        lineStyle: { opacity: 0 },
        areaStyle: { color, opacity: 0.14 },
        symbol: 'none',
        silent: true,
        legendHoverLink: false,
      },
      {
        name: bedsLabel(s.beds),
        type: 'line',
        data: s.points.map((p) => p.median),
        smooth: true,
        showSymbol: single,
        symbolSize: 8,
        lineStyle: { color, width: 2 },
        itemStyle: { color },
      },
    );
  });
  return {
    legend: { data: res.series.map((s) => bedsLabel(s.beds)) },
    tooltip: {
      trigger: 'axis',
      valueFormatter: (v) => fmtUsd(v as number),
    },
    // boundaryGap centers a lone point instead of pinning it to the left edge.
    xAxis: { type: 'category', data: days, boundaryGap: single },
    yAxis: { type: 'value', axisLabel: { formatter: (v: number) => fmtUsd(v) } },
    series,
  };
}

export function distributionOption(res: DistributionResponse): EChartsOption {
  const labels = res.buckets.map((b) => `${fmtUsd(b.min)}`);
  return {
    tooltip: {
      trigger: 'axis',
      formatter: (p: unknown) => {
        const arr = p as { dataIndex: number; value: number }[];
        const b = res.buckets[arr[0].dataIndex];
        return `${fmtUsd(b.min)}–${fmtUsd(b.max)}<br/><b>${b.count}</b> listings`;
      },
    },
    xAxis: {
      type: 'category',
      data: labels,
      axisLabel: { interval: 1, rotate: 0 },
    },
    yAxis: { type: 'value' },
    series: [
      {
        type: 'bar',
        data: res.buckets.map((b) => b.count),
        itemStyle: { color: PALETTE[0], borderRadius: [3, 3, 0, 0] },
        barCategoryGap: '18%',
        barMaxWidth: BAR_MAX_WIDTH,
      },
    ],
  };
}

export function velocityOption(res: VelocityResponse): EChartsOption {
  return {
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: res.distribution.map((d) => d.label) },
    yAxis: { type: 'value' },
    series: [
      {
        type: 'bar',
        data: res.distribution.map((d) => d.count),
        itemStyle: { color: PALETTE[1], borderRadius: [3, 3, 0, 0] },
        barMaxWidth: BAR_MAX_WIDTH,
      },
    ],
  };
}

export function inventoryOption(res: InventoryResponse): EChartsOption {
  const sorted = [...res.counts].sort((a, b) => a.beds - b.beds);
  return {
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: sorted.map((c) => bedsLabel(c.beds)) },
    yAxis: { type: 'value' },
    series: [
      {
        type: 'bar',
        data: sorted.map((c) => c.count),
        itemStyle: { color: PALETTE[3], borderRadius: [3, 3, 0, 0] },
        barMaxWidth: BAR_MAX_WIDTH,
      },
    ],
  };
}

// Scam-rate: stacked reject counts (bars) + scam-rate % line on 2nd axis.
export function scamRateOption(res: ScamRateResponse): EChartsOption {
  const days = res.points.map((p) => p.day);
  const single = days.length < 2;
  return {
    legend: { data: ['Rule', 'LLM', 'Scam rate'] },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: days },
    yAxis: [
      { type: 'value', name: 'rejected' },
      {
        type: 'value',
        name: '%',
        axisLabel: { formatter: (v: number) => `${(v * 100).toFixed(1)}%` },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: 'Rule',
        type: 'bar',
        stack: 'rej',
        data: res.points.map((p) => p.rejected_rule),
        itemStyle: { color: PALETTE[2] },
        barMaxWidth: BAR_MAX_WIDTH,
      },
      {
        name: 'LLM',
        type: 'bar',
        stack: 'rej',
        data: res.points.map((p) => p.rejected_llm),
        itemStyle: { color: PALETTE[4] },
        barMaxWidth: BAR_MAX_WIDTH,
      },
      {
        name: 'Scam rate',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        showSymbol: single,
        symbolSize: 8,
        data: res.points.map((p) => p.scam_rate),
        lineStyle: { color: PALETTE[0], width: 2 },
        itemStyle: { color: PALETTE[0] },
      },
    ],
  };
}
