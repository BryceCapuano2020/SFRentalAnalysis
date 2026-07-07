import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { LastUpdated } from './LastUpdated';
import type { LastRun } from '../api/types';

const { useLastRun } = vi.hoisted(() => ({ useLastRun: vi.fn() }));
vi.mock('../api/queries', () => ({ useLastRun }));

const baseRun: LastRun = {
  id: 1,
  started_at: new Date().toISOString(),
  finished_at: new Date().toISOString(),
  status: 'ok',
  pages_fetched: 10,
  new_count: 2,
  delisted_count: 1,
  rejected_rule: 0,
  rejected_regate: 0,
  rejected_llm: 0,
  parse_errors: 0,
  llm_failopen: 0,
  error: null,
};

describe('LastUpdated', () => {
  it('shows only the live status chip when not stale', () => {
    useLastRun.mockReturnValue({ data: baseRun, isLoading: false, isError: false });
    render(<LastUpdated />);
    expect(screen.getByText('Live')).toBeTruthy();
    expect(screen.queryByText('Stale')).toBeNull();
  });

  it('surfaces a distinct stale treatment when the run is stale, regardless of status', () => {
    useLastRun.mockReturnValue({
      data: { ...baseRun, stale: true },
      isLoading: false,
      isError: false,
    });
    render(<LastUpdated />);
    // Dead scraper: status may still read "ok", but stale must be called out.
    expect(screen.getByText('Stale')).toBeTruthy();
    expect(screen.getByText('Live')).toBeTruthy();
  });

  it('surfaces a distinct snapshot-stale treatment when the matview refresh failed', () => {
    useLastRun.mockReturnValue({
      data: { ...baseRun, matviews_refreshed: false, snapshot_stale: true },
      isLoading: false,
      isError: false,
    });
    render(<LastUpdated />);
    // Healthy scraper (still "Live"), but the post-write refresh failed, so
    // the aggregated dashboard stats are known to lag behind.
    expect(screen.getByText('Live')).toBeTruthy();
    expect(screen.getByText('Showing last good snapshot')).toBeTruthy();
    expect(screen.queryByText('Stale')).toBeNull();
  });

  it('surfaces the re-gate sweep count when the run hid previously-passed listings', () => {
    useLastRun.mockReturnValue({
      data: { ...baseRun, rejected_regate: 4 },
      isLoading: false,
      isError: false,
    });
    render(<LastUpdated />);
    expect(screen.getByText('4 re-gated')).toBeTruthy();
  });

  it('omits the re-gate chip when nothing was swept', () => {
    useLastRun.mockReturnValue({ data: baseRun, isLoading: false, isError: false });
    render(<LastUpdated />);
    expect(screen.queryByText(/re-gated/)).toBeNull();
  });
});
