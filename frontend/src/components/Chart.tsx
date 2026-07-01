// Thin ECharts wrapper: dark theme defaults merged into every option, fixed
// height, responsive resize. All dashboard charts render through this.

import ReactECharts from 'echarts-for-react';
import type { EChartsOption } from 'echarts';

export const PALETTE = [
  '#4c8dff',
  '#3fb950',
  '#d29922',
  '#bc8cff',
  '#f778ba',
  '#56d4dd',
];

const BASE = {
  backgroundColor: 'transparent',
  textStyle: { color: '#9aa7b4', fontFamily: 'inherit' },
  grid: { left: 48, right: 20, top: 28, bottom: 36, containLabel: true },
  tooltip: {
    backgroundColor: '#1c232d',
    borderColor: '#3a4553',
    textStyle: { color: '#e6edf3', fontSize: 12 },
  },
  legend: { textStyle: { color: '#9aa7b4' }, top: 0, itemHeight: 8 },
} as const;

const axisCommon = {
  axisLine: { lineStyle: { color: '#3a4553' } },
  axisLabel: { color: '#9aa7b4', fontSize: 11 },
  splitLine: { lineStyle: { color: '#222a33' } },
};

export function Chart({
  option,
  height = 260,
}: {
  option: EChartsOption;
  height?: number;
}) {
  const merged: EChartsOption = {
    ...BASE,
    color: PALETTE,
    ...option,
    xAxis: applyAxis(option.xAxis) as EChartsOption['xAxis'],
    yAxis: applyAxis(option.yAxis) as EChartsOption['yAxis'],
  };
  return (
    <ReactECharts
      option={merged}
      style={{ height, width: '100%' }}
      notMerge
      opts={{ renderer: 'canvas' }}
    />
  );
}

// merge shared axis styling into whatever the caller passed (single or array).
function applyAxis(axis: unknown): unknown {
  if (axis == null) return axis;
  if (Array.isArray(axis)) return axis.map((a) => ({ ...axisCommon, ...a }));
  return { ...axisCommon, ...(axis as object) };
}
