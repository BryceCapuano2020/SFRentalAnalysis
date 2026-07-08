// Attribution guard (REVIEW.md #18): the detail page keeps the full CL title,
// but must visibly frame it as quoted from the source rather than our own copy.
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { ListingDetail } from './ListingDetail';
import type { DetailListing, ListingDetail as Detail } from '../api/types';

vi.mock('echarts-for-react/lib/core', () => ({ default: () => null }));

const { useListingDetail } = vi.hoisted(() => ({ useListingDetail: vi.fn() }));
vi.mock('../api/queries', () => ({ useListingDetail }));

const listing: DetailListing = {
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
};

// Post-mortem path: the delisted render branch (Header's "Delisted" badge +
// "← Gone" back-link + PostMortemBanner) must actually be exercised, not just
// coded — mirrors the active-case fixture above with lifecycle/post_mortem set.
describe('ListingDetail delisted / post-mortem', () => {
  it('renders the delisted status, Gone back-link, and post-mortem banner', () => {
    const delistedDetail: Detail = {
      ...detail,
      listing: { ...listing, delisted_at: '2026-06-30T09:00:00Z', final_price: 4000, total_cut_pct: -0.05 },
      lifecycle: {
        ...detail.lifecycle,
        last_seen: '2026-06-30T09:00:00Z',
        delisted_at: '2026-06-30T09:00:00Z',
        status: 'delisted',
      },
      post_mortem: {
        final_price: 4000,
        initial_price: 4200,
        total_cut_pct: -0.05,
        days_tracked: 14,
      },
    };
    useListingDetail.mockReturnValue({ data: delistedDetail, isLoading: false, isError: false });
    render(
      <MemoryRouter initialEntries={['/listing/777']}>
        <Routes>
          <Route path="/listing/:id" element={<ListingDetail />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByText('Delisted')).toBeTruthy();
    const backLink = screen.getByRole('link', { name: '← Gone' });
    expect(backLink.getAttribute('href')).toBe('/gone');
    const banner = screen.getByText('Post-mortem').closest('div');
    expect(banner?.textContent).toContain('14d');
    expect(banner?.textContent).toContain('$4,000');
    expect(banner?.textContent).toContain('−5%');
  });
});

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

// V1 comp fallback ladder: a thin hood x beds bucket must render a labeled
// citywide-by-beds read (not a blank/dead panel) — only the true "not enough
// comps at all" case (median still null) should fall back to the dim caveat.
describe('ListingDetail market position — citywide fallback', () => {
  it('labels a citywide-only comp read as SF-wide, not a neighborhood band', () => {
    const citywideDetail: Detail = {
      ...detail,
      comps: { n: 12, median: 3800, p25: null, p75: null, percentile: null, is_citywide: true },
    };
    useListingDetail.mockReturnValue({ data: citywideDetail, isLoading: false, isError: false });
    render(
      <MemoryRouter initialEntries={['/listing/777']}>
        <Routes>
          <Route path="/listing/:id" element={<ListingDetail />} />
        </Routes>
      </MemoryRouter>,
    );
    // price 4200 vs median 3800 → +11%. Text spans several inline <span>s, so
    // read the whole panel's flattened text rather than matching one node.
    const panel = screen.getByText('Market position').closest('section');
    expect(panel?.textContent).toContain('+11% above the $3,800 median of 12 SF-wide 1 BR listings');
    expect(panel?.textContent).toContain('no neighborhood read yet');
    expect(screen.queryByText(/too few comparable listings/)).toBeNull();
  });

  it('still shows the honest "too few" caveat when even citywide is thin', () => {
    useListingDetail.mockReturnValue({ data: detail, isLoading: false, isError: false }); // n:0
    render(
      <MemoryRouter initialEntries={['/listing/777']}>
        <Routes>
          <Route path="/listing/:id" element={<ListingDetail />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByText(/too few comparable listings/)).toBeTruthy();
  });
});
