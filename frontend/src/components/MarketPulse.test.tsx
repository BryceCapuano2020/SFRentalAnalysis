import { render, screen } from '@testing-library/react';
import { vi } from 'vitest';
import { MarketPulse } from './MarketPulse';
import type { MarketResponse } from '../api/types';

const { useMarketStats } = vi.hoisted(() => ({ useMarketStats: vi.fn() }));
vi.mock('../api/queries', () => ({ useMarketStats }));

const base: MarketResponse = {
  by_beds: [
    { beds: 1, label: '1', count: 20, p10: 2000, p25: 2400, median: 2800, p75: 3200, p90: 3600 },
  ],
  supply: [],
  amenities: [{ key: 'pets_any', share: 0.05, median_price: null, median_price_without: null }],
  reposted_share: 0,
  coverage: { active_total: 20, laundry: 0.1, parking: 0.1, housing_type: 0.1 },
};

describe('MarketPulse', () => {
  it('shows a plain empty state for an empty supply flow', () => {
    useMarketStats.mockReturnValue({ data: base, isLoading: false, isError: false });
    render(<MarketPulse />);
    expect(screen.getAllByText('No data').length).toBeGreaterThan(0);
  });

  it('shows the amenity empty state below the coverage floor', () => {
    useMarketStats.mockReturnValue({ data: base, isLoading: false, isError: false });
    render(<MarketPulse />);
    expect(screen.getByText('No data yet')).toBeTruthy();
  });

  it('shows the listing count once real data lands', () => {
    const full: MarketResponse = {
      ...base,
      supply: [{ day: '2026-07-01', new_count: 4, delisted_count: 2 }],
      amenities: [
        { key: 'pets_any', share: 0.6, median_price: 3000, median_price_without: 2800 },
      ],
      coverage: { active_total: 500, laundry: 0.8, parking: 0.7, housing_type: 0.9 },
    };
    useMarketStats.mockReturnValue({ data: full, isLoading: false, isError: false });
    render(<MarketPulse />);
    expect(screen.queryByText('No data yet')).toBeNull();
    expect(screen.getByText('500 listings')).toBeTruthy();
  });
});
