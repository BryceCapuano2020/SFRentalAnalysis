// Smoke test for the onEvents passthrough (drill-through wiring for
// Budget/MapView bar clicks). Mocks the underlying ReactECharts so we can
// assert on the exact props it receives without a real canvas render.
import { render } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Chart } from './Chart';

// Mirrors the handful of props Chart.tsx actually passes to ReactECharts;
// an index signature keeps the JSX excess-property check from tripping on it.
interface MockEChartsProps {
  onEvents?: Record<string, (params: unknown) => void>;
  [key: string]: unknown;
}

const { ReactEChartsMock } = vi.hoisted(() => ({
  ReactEChartsMock: vi.fn((_props: MockEChartsProps) => null),
}));
vi.mock('echarts-for-react', () => ({ default: ReactEChartsMock }));

describe('Chart', () => {
  beforeEach(() => ReactEChartsMock.mockClear());

  it('forwards onEvents to the underlying ECharts instance', () => {
    const onClick = vi.fn();
    render(<Chart option={{}} onEvents={{ click: onClick }} />);
    expect(ReactEChartsMock).toHaveBeenCalledTimes(1);
    expect(ReactEChartsMock.mock.calls[0]![0].onEvents).toEqual({ click: onClick });
  });

  it('stays backward-compatible when onEvents is omitted', () => {
    render(<Chart option={{}} />);
    expect(ReactEChartsMock.mock.calls[0]![0].onEvents).toBeUndefined();
  });
});
