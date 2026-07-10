// Drill-through smoke test: clicking a neighborhood-affordability bar should
// navigate to Listings pre-filtered by that neighborhood + the active budget.
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Budget } from './Budget';
import type { BudgetResponse } from '../api/types';

const { useBudget } = vi.hoisted(() => ({ useBudget: vi.fn() }));
vi.mock('../api/queries', () => ({ useBudget }));

const { navigateMock } = vi.hoisted(() => ({ navigateMock: vi.fn() }));
vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return { ...actual, useNavigate: () => navigateMock };
});

// Mirrors the handful of props Chart.tsx actually passes to ReactECharts;
// an index signature keeps the JSX excess-property check from tripping on it.
interface MockEChartsProps {
  onEvents?: Record<string, (params: { name?: string }) => void>;
  [key: string]: unknown;
}

const { ReactEChartsMock } = vi.hoisted(() => ({
  ReactEChartsMock: vi.fn((_props: MockEChartsProps) => null),
}));
vi.mock('echarts-for-react/lib/core', () => ({ default: ReactEChartsMock }));

const data: BudgetResponse = {
  max_price: 3000,
  beds_min: null,
  beds_max: null,
  total_active: 100,
  affordable: 40,
  affordable_pct: 0.4,
  neighborhoods: [
    { neighborhood_id: 7, name: 'Mission', affordable: 10, total: 20, pct: 0.5 },
  ],
  beds_mix: [],
  median_sqft_affordable: null,
  median_sqft_overall: null,
};

describe('Budget neighborhood-bar drill-through', () => {
  beforeEach(() => {
    navigateMock.mockClear();
    ReactEChartsMock.mockClear();
    useBudget.mockReturnValue({ data, isLoading: false, isError: false });
  });

  it('navigates to /listings pre-filtered by the clicked neighborhood + budget', () => {
    render(
      <MemoryRouter initialEntries={['/budget?max_price=3000']}>
        <Budget />
      </MemoryRouter>,
    );
    const call = ReactEChartsMock.mock.calls.find((c) => c[0].onEvents);
    expect(call).toBeTruthy();
    call![0].onEvents!.click({ name: 'Mission' });
    expect(navigateMock).toHaveBeenCalledWith('/listings?hood=7&max=3000');
  });

  it('carries the beds range when one is active (incl. legacy beds= back-compat)', () => {
    render(
      <MemoryRouter initialEntries={['/budget?max_price=3000&beds=2']}>
        <Budget />
      </MemoryRouter>,
    );
    const call = ReactEChartsMock.mock.calls.find((c) => c[0].onEvents);
    call![0].onEvents!.click({ name: 'Mission' });
    expect(navigateMock).toHaveBeenCalledWith(
      '/listings?hood=7&max=3000&bmin=2&bmax=2',
    );
  });

  it('ignores clicks on a bar it cannot resolve to a known neighborhood', () => {
    render(
      <MemoryRouter initialEntries={['/budget?max_price=3000']}>
        <Budget />
      </MemoryRouter>,
    );
    const call = ReactEChartsMock.mock.calls.find((c) => c[0].onEvents);
    call![0].onEvents!.click({ name: 'Nowhere' });
    expect(navigateMock).not.toHaveBeenCalled();
  });
});

describe('Budget → Listings CTA', () => {
  beforeEach(() => {
    useBudget.mockReturnValue({ data, isLoading: false, isError: false });
  });

  it('links to /listings pre-filtered by the current budget', () => {
    render(
      <MemoryRouter initialEntries={['/budget?max_price=3000']}>
        <Budget />
      </MemoryRouter>,
    );
    const cta = screen.getByRole('link', { name: /see all listings under/i });
    expect(cta.getAttribute('href')).toBe('/listings?max=3000');
  });

  it('carries the beds range when one is active', () => {
    render(
      <MemoryRouter initialEntries={['/budget?max_price=3000&bmin=1&bmax=3']}>
        <Budget />
      </MemoryRouter>,
    );
    const cta = screen.getByRole('link', { name: /see all listings under/i });
    expect(cta.getAttribute('href')).toBe('/listings?max=3000&bmin=1&bmax=3');
  });
});
