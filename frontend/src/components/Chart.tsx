// Thin ECharts wrapper: light "report" theme defaults merged into every option,
// fixed height, responsive resize. All dashboard charts render through this.

import ReactEChartsCore from 'echarts-for-react/lib/core';
import type { ECElementEvent, EChartsOption } from 'echarts';
import echarts from './echarts-setup';

// Categorical palette (report accents), pine-led.
export const PALETTE = [
  '#17604a', // pine
  '#b3541e', // copper
  '#2e5077', // navy-slate
  '#8a8635', // olive
  '#6b4e71', // plum
  '#c19a3d', // ochre
];

const MONO = "'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, monospace";

const BASE = {
  backgroundColor: 'transparent',
  textStyle: { color: '#5a6660', fontFamily: MONO },
  // right ~40 keeps the last date/category label from clipping the plot edge.
  grid: { left: 48, right: 40, top: 28, bottom: 36, containLabel: true },
  tooltip: {
    // confine keeps tall/wide tooltips inside the viewport (no top/left clip).
    confine: true,
    backgroundColor: '#ffffff',
    borderColor: '#e2e4e0',
    borderWidth: 1,
    textStyle: { color: '#1a211c', fontSize: 12, fontFamily: MONO },
    extraCssText: 'box-shadow: 0 1px 2px rgba(26,33,28,0.06);',
  },
  legend: {
    textStyle: { color: '#5a6660', fontFamily: MONO },
    top: 0,
    itemHeight: 8,
  },
} as const;

const axisCommon = {
  axisLine: { lineStyle: { color: '#c9cdc7' } },
  axisLabel: { color: '#1a211c', fontSize: 11, fontFamily: MONO },
  splitLine: { lineStyle: { color: '#e2e4e0' } },
};

export function Chart({
  option,
  height = 260,
  onEvents,
  ariaLabel = 'Data visualization',
}: {
  option: EChartsOption;
  height?: number;
  // e.g. { click: (p: ECElementEvent) => ... } — drill-through from a bar/point.
  onEvents?: Record<string, (params: ECElementEvent) => void>;
  // Text alternative for screen readers; canvas charts have no native content.
  ariaLabel?: string;
}) {
  // Respect the OS-level motion preference; call sites can still opt back in
  // by setting `option.animation` explicitly.
  const reducedMotion =
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false;

  const merged: EChartsOption = {
    ...BASE,
    color: PALETTE,
    ...(reducedMotion ? { animation: false } : {}),
    ...option,
    xAxis: applyAxis(option.xAxis) as EChartsOption['xAxis'],
    yAxis: applyAxis(option.yAxis) as EChartsOption['yAxis'],
  };
  return (
    <ReactEChartsCore
      echarts={echarts}
      option={merged}
      style={{ height, width: '100%' }}
      notMerge
      opts={{ renderer: 'canvas' }}
      onEvents={onEvents}
      role="img"
      aria-label={ariaLabel}
    />
  );
}

// merge shared axis styling into whatever the caller passed (single or array).
function applyAxis(axis: unknown): unknown {
  if (axis == null) return axis;
  if (Array.isArray(axis)) return axis.map((a) => ({ ...axisCommon, ...a }));
  return { ...axisCommon, ...(axis as object) };
}
