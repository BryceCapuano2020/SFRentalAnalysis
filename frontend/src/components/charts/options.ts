// Pure response → EChartsOption transforms. Kept side-effect-free for unit tests.

import type { EChartsOption } from 'echarts';
import type {
  BudgetResponse,
  InventoryResponse,
  MarketSupplyPoint,
  RentByBedsResponse,
  RepostsResponse,
  ScamRateResponse,
  TrendsResponse,
  VelocityResponse,
} from '../../api/types';
import { PALETTE } from '../Chart';
import { bedsLabel, fmtInt, fmtPct, fmtUsd, fmtUsdK } from '../../utils/format';

// Keeps single-category bars from ballooning to full plot width (e.g. one day
// of scrape data, or a hood/bed filter with a single bucket).
const BAR_MAX_WIDTH = 44;

// 90th percentile of ascending-sortable values (nearest-rank). Used to size
// the volume-overlay axis off a robust "typical high day" rather than the
// raw max, so one backfill spike can't flatten every other bar.
function p90(values: number[]): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const idx = Math.min(sorted.length - 1, Math.ceil(0.9 * sorted.length) - 1);
  return sorted[Math.max(0, idx)];
}

// Trend: one median line per bed series + a shaded p25–p75 band per series,
// plus a background "volume-under-price" bar per day (count of new vetted
// listings, summed across bed series) on a hidden secondary axis.
// Band drawn as transparent base + stacked (p75-p25) area.
export function trendOption(res: TrendsResponse): EChartsOption {
  // A 0-point series has nothing to plot (drop it — no phantom line/legend
  // entry). Kept as its own list so the legend matches what actually renders.
  const plottable = res.series.filter((s) => s.points.length > 0);
  // Sorted union of every plotted series' days — trusting only series[0] here
  // would silently drop days another bed bucket has that it doesn't.
  const days = Array.from(
    new Set(plottable.flatMap((s) => s.points.map((p) => p.day))),
  ).sort();
  // With a single day (first-scrape state) lines have no segment to draw, so
  // surface each median as a visible point instead of an invisible line.
  const single = days.length < 2;

  // New vetted listings per day, summed across all plotted bed series.
  const newByDay = new Map<string, number>();
  plottable.forEach((s) => {
    s.points.forEach((p) => {
      newByDay.set(p.day, (newByDay.get(p.day) ?? 0) + p.n);
    });
  });
  const newTotals = days.map((d) => newByDay.get(d) ?? 0);
  const positiveTotals = newTotals.filter((v) => v > 0);
  // Cap the hidden volume axis at ~3.3x the typical high day, so bars fill
  // only the bottom ~30% of the plot and never compete with the price lines.
  const volumeCap = Math.max(Math.ceil(3.3 * p90(positiveTotals)), 1);

  // Pushed first so it renders behind the bands/lines (ECharts draws series
  // back-to-front); rides yAxisIndex 1 (hidden, 0–volumeCap) so it never
  // shares — and gets swamped by — the dollar axis.
  const series: EChartsOption['series'] = [
    {
      name: 'New listings',
      type: 'bar',
      yAxisIndex: 1,
      data: newTotals,
      itemStyle: { color: 'rgba(23,96,74,0.12)', borderRadius: [2, 2, 0, 0] },
      barMaxWidth: 14,
      barCategoryGap: '35%',
      silent: true,
      legendHoverLink: false,
    },
  ];
  plottable.forEach((s, i) => {
    // Under 3 points, a connecting line/band implies a trajectory the data
    // can't support — show discrete median markers instead, per-series (a
    // thin bed bucket can be sparse even when the window overall isn't).
    const sparse = s.points.length < 3;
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
        // Helper series for the band — keep it out of the axis tooltip.
        tooltip: { show: false },
      },
      {
        name: `${bedsLabel(s.beds)} band`,
        type: 'line',
        stack: stackId,
        data: s.points.map((p) => p.p75 - p.p25),
        lineStyle: { opacity: 0 },
        // Sparse: no shaded connect either — a 2-point trapezoid is the same
        // misleading trend shape as the line it replaces.
        areaStyle: { color, opacity: sparse ? 0 : 0.1 },
        symbol: 'none',
        silent: true,
        legendHoverLink: false,
        tooltip: { show: false },
      },
      {
        name: bedsLabel(s.beds),
        type: 'line',
        data: s.points.map((p) => p.median),
        smooth: true,
        showSymbol: single || sparse,
        symbolSize: 8,
        lineStyle: sparse ? { opacity: 0 } : { color, width: 2 },
        itemStyle: { color },
      },
    );
  });
  return {
    legend: { data: plottable.map((s) => bedsLabel(s.beds)) },
    // Up to 6 series wrap to 2 legend rows on a narrow card — BASE.grid's
    // top (28) only clears one row, so the second row collides with the
    // topmost y-axis tick. Extra top clearance covers the 2-row case; other
    // grid edges still inherit from BASE (Chart.tsx deep-merges grid).
    grid: { top: 56 },
    tooltip: {
      trigger: 'axis',
      formatter: (params: unknown) => {
        const arr = params as {
          marker: string;
          seriesName: string;
          value: number | null | undefined;
          axisValueLabel: string;
        }[];
        if (!arr.length) return '';
        const day = arr[0].axisValueLabel;
        const rows = arr
          .filter(
            (p) =>
              p.value != null &&
              p.seriesName !== 'New listings' &&
              !p.seriesName.endsWith(' p25') &&
              !p.seriesName.endsWith(' band'),
          )
          .map((p) => `${p.marker}${p.seriesName} <b>${fmtUsd(p.value as number)}</b>`)
          .join('<br/>');
        const n = newByDay.get(day) ?? 0;
        return `${day}${rows ? `<br/>${rows}` : ''}<br/>New (vetted): <b>${fmtInt(n)}</b>`;
      },
    },
    // boundaryGap centers a lone point instead of pinning it to the left edge.
    xAxis: { type: 'category', data: days, boundaryGap: single },
    yAxis: [
      { type: 'value', axisLabel: { formatter: (v: number) => fmtUsdK(v) } },
      // Hidden volume axis: bars read as a background texture, not a second
      // dataset — no ticks, no gridlines, no label.
      { show: false, min: 0, max: volumeCap, splitLine: { show: false }, axisLabel: { show: false } },
    ],
    series,
  };
}

// Rent per bedroom: median rent-per-bed with a floating p25–p75 range,
// echoing the rent-trend chart's median+band aesthetic. Studios (beds=0)
// aren't divided and show raw whole-unit rent. The band is a transparent
// base bar (lifts to p25) + a translucent (p75−p25) bar stacked on top;
// the median rides as a flat tick across the same bar column.
export function rentByBedsOption(res: RentByBedsResponse): EChartsOption {
  const rows = [...res.rows].sort((a, b) => a.beds - b.beds);
  const color = PALETTE[0];
  // Studios (beds=0) can't be divided — kept as their own whole-unit category.
  const perBed = (v: number, beds: number) => (beds > 0 ? v / beds : v);
  return {
    grid: { left: 12, right: 12, top: 16, bottom: 24, containLabel: true },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (p: unknown) => {
        const r = rows[(p as { dataIndex: number }[])[0].dataIndex];
        return `${bedsLabel(r.beds)}<br/><b>${fmtUsd(perBed(r.median, r.beds))}</b>${
          r.beds > 0 ? ' /BR' : ''
        } median<br/>${fmtUsd(perBed(r.p25, r.beds))}–${fmtUsd(perBed(r.p75, r.beds))} · n=${r.count}`;
      },
    },
    xAxis: { type: 'category', data: rows.map((r) => bedsLabel(r.beds)) },
    yAxis: { type: 'value', axisLabel: { formatter: (v: number) => fmtUsdK(v) } },
    series: [
      // Transparent base lifts the visible band up to p25.
      {
        type: 'bar',
        stack: 'iqr',
        data: rows.map((r) => perBed(r.p25, r.beds)),
        itemStyle: { color: 'transparent' },
        silent: true,
        tooltip: { show: false },
        barMaxWidth: BAR_MAX_WIDTH,
      },
      // Translucent p25–p75 range.
      {
        type: 'bar',
        stack: 'iqr',
        data: rows.map((r) => perBed(r.p75, r.beds) - perBed(r.p25, r.beds)),
        itemStyle: { color, opacity: 0.18, borderRadius: 2 },
        barMaxWidth: BAR_MAX_WIDTH,
      },
      // Median tick — a flat solid marker per bed (line series with symbols
      // only, no connecting line), echoing the trend chart's median markers.
      {
        type: 'line',
        data: rows.map((r) => perBed(r.median, r.beds)),
        symbol: 'rect',
        symbolSize: [BAR_MAX_WIDTH, 3],
        lineStyle: { opacity: 0 },
        itemStyle: { color },
        silent: true,
        tooltip: { show: false },
      },
    ],
  };
}

export function velocityOption(res: VelocityResponse): EChartsOption {
  return {
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: res.distribution.map((d) => d.label) },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      {
        type: 'bar',
        data: res.distribution.map((d) => d.count),
        itemStyle: { color: PALETTE[0], borderRadius: [2, 2, 0, 0] },
        barMaxWidth: BAR_MAX_WIDTH,
      },
    ],
  };
}

export function inventoryOption(res: InventoryResponse): EChartsOption {
  const sorted = [...res.counts].sort((a, b) => a.beds - b.beds);
  return {
    tooltip: { trigger: 'axis' },
    // interval:0 forces every bed label (1BR/3BR/5BR were silently skipped);
    // rotate:30 keeps them from colliding.
    xAxis: {
      type: 'category',
      data: sorted.map((c) => bedsLabel(c.beds)),
      axisLabel: { interval: 0, rotate: 30 },
    },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      {
        type: 'bar',
        data: sorted.map((c) => c.count),
        itemStyle: { color: PALETTE[0], borderRadius: [2, 2, 0, 0] },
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
    tooltip: {
      trigger: 'axis',
      // Scam rate is a fraction — render it as % to match its axis, not 0.0927.
      formatter: (params: unknown) => {
        const arr = params as {
          marker: string;
          seriesName: string;
          value: number;
          axisValueLabel: string;
        }[];
        const rows = arr
          .map((p) => {
            const v =
              p.seriesName === 'Scam rate'
                ? `${(p.value * 100).toFixed(1)}%`
                : `${p.value}`;
            return `${p.marker}${p.seriesName} <b>${v}</b>`;
          })
          .join('<br/>');
        return `${arr[0].axisValueLabel}<br/>${rows}`;
      },
    },
    xAxis: { type: 'category', data: days },
    // No yAxis.name: the % axis is already self-labeled by its formatter, and
    // the count axis is unambiguous once the legend (Rule/LLM/Scam rate) is
    // visible. A name would sit at top:0 too, the same row as the legend —
    // colliding on narrow cards (see trendOption/legend merge fix above).
    yAxis: [
      { type: 'value' },
      {
        type: 'value',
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
        itemStyle: { color: PALETTE[1] },
        barMaxWidth: BAR_MAX_WIDTH,
      },
      {
        name: 'LLM',
        type: 'bar',
        stack: 'rej',
        data: res.points.map((p) => p.rejected_llm),
        itemStyle: { color: PALETTE[2] },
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

// Reposts: daily bar series — a listing reappearing under a new post,
// a churn signal over the window.
export function repostsOption(res: RepostsResponse): EChartsOption {
  const days = res.events.map((e) => e.day);
  return {
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: days },
    yAxis: { type: 'value' },
    series: [
      {
        name: 'Reposts',
        type: 'bar',
        data: res.events.map((e) => e.reposts),
        itemStyle: { color: PALETTE[1], borderRadius: [2, 2, 0, 0] },
        barMaxWidth: BAR_MAX_WIDTH,
      },
    ],
  };
}

// Supply flow: diverging daily bars — new listings up (pine), delistings down
// (copper). Short history (a couple days of inflow) reads honestly as sparse
// bars on a fixed 14-day axis; the shared axis keeps day-2 reality obvious.
export function supplyOption(supply: MarketSupplyPoint[]): EChartsOption {
  const days = supply.map((p) => p.day.slice(5)); // MM-DD
  return {
    // Pinned to the bottom edge with a short swatch — grid.bottom below
    // reserves enough room so it never overlaps the date labels above it
    // (the default legend/grid spacing collided here with 14 categories).
    // itemHeight inherits from BASE.legend (Chart.tsx deep-merges legend).
    legend: { data: ['New', 'Delisted'], bottom: 0 },
    grid: { left: 40, right: 12, top: 32, bottom: 46, containLabel: true },
    tooltip: {
      trigger: 'axis',
      formatter: (p: unknown) => {
        const arr = p as { dataIndex: number }[];
        const e = supply[arr[0].dataIndex];
        // MM-DD to match the axis (avoid a stray full-ISO year in the tooltip).
        return `${e.day.slice(5)}<br/>New <b>${e.new_count}</b> · Delisted <b>${e.delisted_count}</b>`;
      },
    },
    xAxis: { type: 'category', data: days },
    yAxis: {
      type: 'value',
      axisLabel: { formatter: (v: number) => `${Math.abs(v)}` },
    },
    series: [
      {
        name: 'New',
        type: 'bar',
        stack: 'flow',
        data: supply.map((p) => p.new_count),
        itemStyle: { color: PALETTE[0], borderRadius: [2, 2, 0, 0] },
        barMaxWidth: 16,
      },
      {
        name: 'Delisted',
        type: 'bar',
        stack: 'flow',
        data: supply.map((p) => -p.delisted_count),
        itemStyle: { color: PALETTE[1], borderRadius: [0, 0, 2, 2] },
        barMaxWidth: 16,
      },
    ],
  };
}

// --- budget explorer -------------------------------------------------------

// Pine ramp: light → strong pine (matches --pine..--pine-strong). t in [0,1].
const PINE_LIGHT = [122, 168, 152];
const PINE_DARK = [15, 71, 54];
function pineRamp(t: number): string {
  const c = PINE_LIGHT.map((lo, i) => Math.round(lo + (PINE_DARK[i] - lo) * t));
  return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
}

// Horizontal affordable-% bar, most-affordable first. Top N only; already
// ordered by the API, we reverse for ECharts' bottom→top category axis so #1
// lands on top, and ramp the pine so the top bar is darkest.
export function budgetHoodOption(
  res: BudgetResponse,
  topN = 15,
): EChartsOption {
  const ordered = [...res.neighborhoods.slice(0, topN)].reverse();
  const n = ordered.length;
  return {
    // Fixed left gutter matched to the label truncate width → deterministic,
    // no clipping of long neighborhood names ("Castro/Upper Market" now fits).
    grid: { left: 164, right: 52, top: 8, bottom: 28, containLabel: false },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (p: unknown) => {
        const h = ordered[(p as { dataIndex: number }[])[0].dataIndex];
        return `${h.name}<br/><b>${fmtPct(h.pct)}</b> affordable · ${
          h.affordable
        }/${h.total}`;
      },
    },
    xAxis: {
      type: 'value',
      max: 1,
      // Fixed interval (0/50/100%) so the 0% baseline always renders — ECharts'
      // auto-thinning was dropping it unpredictably at narrow widths. The
      // ~60px plot width at 320px (grid gutters are fixed for label space)
      // can't fit a finer 25%-step set without collision, so 3 ticks it is.
      interval: 0.5,
      axisLabel: {
        formatter: (v: number) => `${Math.round(v * 100)}%`,
      },
    },
    yAxis: {
      type: 'category',
      data: ordered.map((h) => h.name),
      // Cap long names with an ellipsis so they never overflow the gutter; the
      // tooltip carries the full name.
      axisLabel: { fontSize: 11, width: 150, overflow: 'truncate', margin: 8 },
    },
    series: [
      {
        type: 'bar',
        data: ordered.map((h, i) => ({
          value: h.pct,
          itemStyle: {
            color: pineRamp(n > 1 ? i / (n - 1) : 1),
            borderRadius: [0, 2, 2, 0],
          },
        })),
        barMaxWidth: 18,
        label: {
          show: true,
          position: 'right',
          formatter: (p: unknown) => fmtPct((p as { value: number }).value),
          color: '#5a6660',
          fontSize: 11,
        },
      },
    ],
  };
}

// Beds mix under budget — vertical mini bars.
export function budgetBedsOption(res: BudgetResponse): EChartsOption {
  return {
    tooltip: { trigger: 'axis' },
    xAxis: {
      type: 'category',
      data: res.beds_mix.map((c) => bedsLabel(c.beds)),
      axisLabel: { interval: 0, rotate: 30 },
    },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      {
        type: 'bar',
        data: res.beds_mix.map((c) => c.count),
        itemStyle: { color: PALETTE[0], borderRadius: [2, 2, 0, 0] },
        barMaxWidth: BAR_MAX_WIDTH,
      },
    ],
  };
}

// Median sqft under budget vs the whole market — two bars (pine vs muted).
export function budgetSqftOption(res: BudgetResponse): EChartsOption {
  const data = [
    { name: 'Under budget', value: res.median_sqft_affordable ?? 0 },
    { name: 'Whole market', value: res.median_sqft_overall ?? 0 },
  ];
  return {
    tooltip: {
      trigger: 'axis',
      valueFormatter: (v) => `${fmtInt(v as number)} sqft`,
    },
    xAxis: { type: 'category', data: data.map((d) => d.name) },
    yAxis: { type: 'value' },
    series: [
      {
        type: 'bar',
        data: data.map((d, i) => ({
          value: d.value,
          itemStyle: {
            color: i === 0 ? PALETTE[0] : '#c9cdc7',
            borderRadius: [2, 2, 0, 0],
          },
        })),
        barMaxWidth: 56,
      },
    ],
  };
}
