// Attribution guard (REVIEW.md #18): the detail page keeps the full CL title,
// but must visibly frame it as quoted from the source rather than our own copy.
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { ListingDetail } from './ListingDetail';
import type { Listing, ListingDetail as Detail } from '../api/types';

vi.mock('echarts-for-react', () => ({ default: () => null }));

const { useListingDetail } = vi.hoisted(() => ({ useListingDetail: vi.fn() }));
vi.mock('../api/queries', () => ({ useListingDetail }));

const listing: Listing = {
  cl_post_id: 777,
  title: 'HUGE SUNNY LOFT!! Won\'t last!!',
  price: 4200,
  beds: 1,
  baths: 1,
  sqft: 700,
  neighborhood: 'SoMa',
  posted_at: '2026-06-20T00:00:00Z',
  first_seen: '2026-06-20T00:00:00Z',
  days_on_market: 14,
  url: 'https://sfbay.craigslist.org/sfc/apa/d/listing/777.html',
  concessions: [],
  vs_market: null,
  comp_count: null,
  price_cut: null,
  repost_count: 1,
  group_first_seen: '2026-06-20T00:00:00Z',
  amenities: {
    pets_cat: false,
    pets_dog: false,
    furnished: false,
    no_smoking: false,
    laundry: null,
    parking: null,
    housing_type: null,
  },
  leverage_tier: null,
  delisted_at: null,
  final_price: null,
  total_cut_pct: null,
};

const detail: Detail = {
  listing,
  price_timeline: [{ price: 4200, observed_at: '2026-06-20T00:00:00Z' }],
  comps: { n: 0, median: null, p25: null, p75: null, percentile: null },
  repost_group: null,
  lifecycle: {
    posted_at: '2026-06-20T00:00:00Z',
    first_seen: '2026-06-20T00:00:00Z',
    last_seen: '2026-07-03T00:00:00Z',
    delisted_at: null,
    days_on_market: 14,
    status: 'active',
  },
  post_mortem: null,
  leverage: {
    tier: null,
    reason: 'insufficient_data',
    components: {
      price_position: { percentile: null, n: 0 },
      market_time: { ratio: null, dom: 14, norm_median: null, norm_n: null, scope: null },
      cuts: { count: 0, cumulative_pct: 0 },
      repost_persistence: { group_size: 1, group_days: null },
      competition: { active_comps: 0 },
    },
  },
};

describe('ListingDetail title attribution', () => {
  it('frames the quoted title as sourced from the original Craigslist post', () => {
    useListingDetail.mockReturnValue({ data: detail, isLoading: false, isError: false });
    render(
      <MemoryRouter initialEntries={['/listing/777']}>
        <Routes>
          <Route path="/listing/:id" element={<ListingDetail />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByText(listing.title)).toBeTruthy();
    const attribution = screen.getByRole('link', {
      name: /title from the original craigslist post/i,
    });
    expect(attribution.getAttribute('href')).toBe(listing.url);
    expect(attribution.getAttribute('target')).toBe('_blank');
    expect(attribution.getAttribute('rel')).toBe('noreferrer');
  });
});
