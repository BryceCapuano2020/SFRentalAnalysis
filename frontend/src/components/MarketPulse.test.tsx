// Cold-start reframe (Finding V5): a young tracker legitimately has thin/empty
// supply, coverage, and amenity data. These render confident "tracking since
// launch" copy instead of a bare "no data" / raw "accruing" fragment.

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
  cuts: { share_with_cut: 0, median_cut_pct: null },
  amenities: [{ key: 'pets_any', share: 0.05, median_price: null, median_price_without: null }],
  reposted_share: 0,
  coverage: { active_total: 20, laundry: 0.1, parking: 0.1, housing_type: 0.1 },
};

describe('MarketPulse cold-start framing', () => {
  it('reframes an empty supply flow as tracking-since-launch, not a bare empty state', () => {
    useMarketStats.mockReturnValue({ data: base, isLoading: false, isError: false });
    render(<MarketPulse />);
    expect(
      screen.getByText(/tracking since launch — new vs\. delisted volume fills in day by day/i),
    ).toBeTruthy();
  });

  it('reframes thin disclosure coverage with the same confident phrasing', () => {
    useMarketStats.mockReturnValue({ data: base, isLoading: false, isError: false });
    render(<MarketPulse />);
    expect(screen.getByText(/tracking since launch — coverage grows as inventory churns/i)).toBeTruthy();
  });

  it('reframes the amenity-premiums empty state below the coverage floor', () => {
    useMarketStats.mockReturnValue({ data: base, isLoading: false, isError: false });
    render(<MarketPulse />);
    expect(screen.getByText(/premiums fill in as amenity coverage grows/i)).toBeTruthy();
  });

  it('drops the cold-start copy once real coverage/supply/amenity data lands', () => {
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
    expect(screen.queryByText(/tracking since launch/i)).toBeNull();
    expect(screen.getByText(/500 active listings/)).toBeTruthy();
  });
});
