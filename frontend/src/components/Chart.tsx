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
  '#a3801f', // ochre (darkened for 3:1 graphical-object contrast vs white)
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
    legend: mergeLegend(option.legend),
    tooltip: mergeComponent(BASE.tooltip, option.tooltip) as EChartsOption['tooltip'],
    grid: mergeComponent(BASE.grid, option.grid) as EChartsOption['grid'],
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

// merge a BASE component (tooltip/grid) into the caller's override — the
// same one-level pattern as applyAxis, so a builder only needs to specify
// what differs from BASE instead of redefining the whole component.
function mergeComponent(base: object, override: unknown): unknown {
  if (override == null) return base;
  if (Array.isArray(override)) return override;
  return { ...base, ...(override as object) };
}

// legend needs one extra rule beyond mergeComponent: top/bottom are
// alternative vertical anchors, not additive. BASE pins `top: 0`; a builder
// that pins `bottom` instead (e.g. supplyOption) means it explicitly wants
// the other edge, so drop BASE's top rather than stacking both.
function mergeLegend(override: EChartsOption['legend']): EChartsOption['legend'] {
  const merged = mergeComponent(BASE.legend, override) as Record<string, unknown>;
  if (
    override != null &&
    !Array.isArray(override) &&
    'bottom' in override &&
    !('top' in override)
  ) {
    delete merged.top;
  }
  return merged as EChartsOption['legend'];
}
