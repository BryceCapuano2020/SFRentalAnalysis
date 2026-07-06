import { render, screen, fireEvent } from '@testing-library/react';
import { createElement } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Gone, hasCuts, isSameCycle } from './Gone';
import type { DelistedListing, Paginated } from '../api/types';

describe('hasCuts (Δ column guard)', () => {
  it('is false when every loaded row has a null lifetime cut', () => {
    expect(hasCuts([{ total_cut_pct: null }, { total_cut_pct: null }])).toBe(false);
    expect(hasCuts([])).toBe(false);
  });

  it('self-restores once any row carries a cut', () => {
    expect(hasCuts([{ total_cut_pct: null }, { total_cut_pct: -0.05 }])).toBe(true);
    // A recorded 0 still counts as data (not the null "no cuts" sentinel).
    expect(hasCuts([{ total_cut_pct: 0 }])).toBe(true);
  });
});

describe('isSameCycle (DOM=0 archive noise)', () => {
  it('flags same-cycle delists (DOM 0) only', () => {
    expect(isSameCycle(0)).toBe(true);
    expect(isSameCycle(1)).toBe(false);
    expect(isSameCycle(null)).toBe(false);
  });
});

// Keyboard/AT basics (REVIEW.md #34): row links must be client-side
// (react-router Link), not raw <a href> full page reloads.
const { useDelistedListings, useNeighborhoods } = vi.hoisted(() => ({
  useDelistedListings: vi.fn(),
  useNeighborhoods: vi.fn(),
}));
vi.mock('../api/queries', () => ({ useDelistedListings, useNeighborhoods }));

const delisted: DelistedListing = {
  cl_post_id: 999,
  title: 'Charming delisted 1BR',
  price: 2800,
  beds: 1,
  baths: 1,
  sqft: 650,
  neighborhood: 'Sunset',
  posted_at: '2026-06-01T00:00:00Z',
  first_seen: '2026-06-01T00:00:00Z',
  days_on_market: 12,
  url: 'https://sfbay.craigslist.org/sfc/apa/d/listing/999.html',
  concessions: [],
  vs_market: null,
  comp_count: null,
  price_cut: null,
  repost_count: 1,
  group_first_seen: '2026-06-01T00:00:00Z',
  amenities: {
    pets_cat: false,
    pets_dog: false,
    furnished: false,
    no_smoking: false,
    laundry: null,
    parking: null,
    housing_type: null,
  },
  delisted_at: '2026-06-13T00:00:00Z',
  final_price: 2750,
  total_cut_pct: null,
};

const data: Paginated<DelistedListing> = { data: [delisted], page: 1, total: 1 };

describe('Gone row links', () => {
  beforeEach(() => {
    useNeighborhoods.mockReturnValue({ data: [{ id: 1, name: 'Sunset' }] });
    useDelistedListings.mockReturnValue({ data, isLoading: false, isError: false });
  });

  it('navigates client-side instead of doing a full page reload', () => {
    render(
      createElement(
        MemoryRouter,
        { initialEntries: ['/gone'] },
        createElement(Routes, null, [
          createElement(Route, { key: 'gone', path: '/gone', element: createElement(Gone) }),
          createElement(Route, {
            key: 'detail',
            path: '/listing/:id',
            element: createElement('div', null, 'Listing detail'),
          }),
        ]),
      ),
    );
    const links = screen.getAllByRole('link', { name: `Listing #${delisted.cl_post_id}` });
    expect(links.length).toBeGreaterThan(0); // table row + mobile card
    for (const link of links) {
      expect(link.getAttribute('href')).toBe(`/listing/${delisted.cl_post_id}`);
    }
    expect(screen.queryByText(delisted.title)).toBeNull();
    // A real <a href> would attempt a full navigation jsdom can't perform;
    // a router Link instead swaps the route in place.
    fireEvent.click(links[0]!);
    expect(screen.getByText('Listing detail')).toBeTruthy();
  });
});
