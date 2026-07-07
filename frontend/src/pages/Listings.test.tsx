// Republication guard (REVIEW.md #18): the aggregated table/card views must not
// echo the full Craigslist title — link text is a neutral id label, and the
// raw title must not leak back in via a title="" tooltip either.
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Listings } from './Listings';
import type { Listing, Paginated } from '../api/types';

const { useListings, useNeighborhoods } = vi.hoisted(() => ({
  useListings: vi.fn(),
  useNeighborhoods: vi.fn(),
}));
vi.mock('../api/queries', () => ({ useListings, useNeighborhoods }));

const listing: Listing = {
  cl_post_id: 12345,
  price: 3200,
  beds: 2,
  baths: 1,
  sqft: 900,
  neighborhood: 'Mission',
  posted_at: '2026-06-30T00:00:00Z',
  first_seen: '2026-06-30T00:00:00Z',
  days_on_market: 3,
  concessions: [],
  vs_market: null,
  comp_count: null,
  price_cut: null,
  repost_count: 1,
  group_first_seen: '2026-06-30T00:00:00Z',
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

const data: Paginated<Listing> = { data: [listing], page: 1, total: 1 };

describe('Listings row label', () => {
  beforeEach(() => {
    useNeighborhoods.mockReturnValue({ data: [{ id: 1, name: 'Mission' }] });
    useListings.mockReturnValue({ data, isLoading: false, isError: false });
  });

  it('links with a neutral id label, not the full CL title', () => {
    render(
      <MemoryRouter initialEntries={['/listings']}>
        <Listings />
      </MemoryRouter>,
    );
    const links = screen.getAllByRole('link', { name: 'Listing #12345' });
    expect(links.length).toBeGreaterThan(0); // table row + mobile card
    for (const link of links) {
      expect(link.getAttribute('href')).toBe('/listing/12345');
      expect(link.hasAttribute('title')).toBe(false);
    }
    // No CL title on the list row at all — enforced by Listing's shape (bulk
    // feed), not just by what happens to render.
  });
});

// Keyboard/AT basics (REVIEW.md #34): sortable headers must be operable
// without a mouse and announce their state via aria-sort.
describe('Listings sortable headers', () => {
  beforeEach(() => {
    useNeighborhoods.mockReturnValue({ data: [{ id: 1, name: 'Mission' }] });
    useListings.mockReturnValue({ data, isLoading: false, isError: false });
  });

  it('reflects the active sort column via aria-sort and toggles on Enter', () => {
    render(
      <MemoryRouter initialEntries={['/listings']}>
        <Listings />
      </MemoryRouter>,
    );
    // aria-sort lives on the <th> (columnheader role); the click/keyboard
    // target is the nested <button>.
    // Default sort is Posted desc.
    const posted = screen.getByRole('button', { name: /^Posted/ });
    expect(posted.closest('th')?.getAttribute('aria-sort')).toBe('descending');
    // Exact match: a "Price drops" filter chip also renders as a button.
    const price = screen.getByRole('button', { name: 'Price' });
    expect(price.closest('th')?.getAttribute('aria-sort')).toBe('none');

    fireEvent.keyDown(price, { key: 'Enter' });
    expect(price.closest('th')?.getAttribute('aria-sort')).toBe('descending');
    expect(posted.closest('th')?.getAttribute('aria-sort')).toBe('none');
  });
});

// Native `title` tooltips aren't keyboard-reachable or reliably exposed to
// screen readers (REVIEW.md a11y gap) — DOM/VS MKT must use the focusable
// InfoTip affordance instead, with the header keeping a clean accessible name.
describe('Listings DOM/VS MKT header tooltips', () => {
  beforeEach(() => {
    useNeighborhoods.mockReturnValue({ data: [{ id: 1, name: 'Mission' }] });
    useListings.mockReturnValue({ data, isLoading: false, isError: false });
  });

  it('exposes DOM/VS MKT explanations via a focusable InfoTip, not a bare title', () => {
    render(
      <MemoryRouter initialEntries={['/listings']}>
        <Listings />
      </MemoryRouter>,
    );

    // DOM/VS MKT: the sort button (accessible name from its own text only)
    // and the InfoTip trigger are sibling elements inside the shared <th>.
    const dom = screen.getByRole('button', { name: 'DOM' });
    expect(dom.hasAttribute('title')).toBe(false);
    const domTip = screen.getByRole('button', { name: 'What is DOM?' });
    expect(domTip.tagName).toBe('BUTTON');
    expect(dom.closest('th')?.contains(domTip)).toBe(true);

    const vsMkt = screen.getByRole('button', { name: 'VS MKT' });
    expect(vsMkt.hasAttribute('title')).toBe(false);
    const vsMktTip = screen.getByRole('button', { name: 'What is VS MKT?' });
    expect(vsMkt.closest('th')?.contains(vsMktTip)).toBe(true);
  });
});

// V1 comp fallback ladder: when the hood x beds bucket was too thin and
// vs_market/comp_count fell back to the citywide-by-beds tier, the VS MKT
// cell's tooltip must label it as a wider, neighborhood-blind read instead of
// silently presenting it as a same-hood comparison.
describe('Listings VS MKT citywide fallback label', () => {
  it('labels a citywide fallback read as SF-wide, not same-hood', () => {
    const citywideListing: Listing = {
      ...listing,
      vs_market: -0.1,
      comp_count: 12,
      vs_market_citywide: true,
    };
    useNeighborhoods.mockReturnValue({ data: [{ id: 1, name: 'Mission' }] });
    useListings.mockReturnValue({
      data: { data: [citywideListing], page: 1, total: 1 },
      isLoading: false,
      isError: false,
    });
    render(
      <MemoryRouter initialEntries={['/listings']}>
        <Listings />
      </MemoryRouter>,
    );
    const cell = screen.getByTitle(
      '−10% below the median of 12 SF-wide 2 BR listings — no neighborhood read yet',
    );
    expect(cell.textContent).toBe('−10%');
  });

  it('flags a truly thin comp bucket (even citywide) distinctly from a hood read', () => {
    useNeighborhoods.mockReturnValue({ data: [{ id: 1, name: 'Mission' }] });
    useListings.mockReturnValue({ data, isLoading: false, isError: false });
    render(
      <MemoryRouter initialEntries={['/listings']}>
        <Listings />
      </MemoryRouter>,
    );
    const cell = screen.getByTitle('Not enough comparable listings yet, even citywide');
    expect(cell.textContent).toBe('—');
  });
});

// Data-driven quick-filter chips (REVIEW.md P2): each toggles its own
// ListingFilters boolean via the URL, independent of the others.
describe('Listings quick-filter chips', () => {
  beforeEach(() => {
    useNeighborhoods.mockReturnValue({ data: [{ id: 1, name: 'Mission' }] });
    useListings.mockReturnValue({ data, isLoading: false, isError: false });
  });

  it('toggles aria-pressed and re-queries with the matching filter key set', () => {
    render(
      <MemoryRouter initialEntries={['/listings']}>
        <Listings />
      </MemoryRouter>,
    );
    const chip = screen.getByRole('button', { name: 'Concessions' });
    expect(chip.getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(chip);

    expect(chip.getAttribute('aria-pressed')).toBe('true');
    const lastCall = useListings.mock.calls.at(-1);
    expect(lastCall?.[0]).toMatchObject({ has_concession: true });
    // Unrelated chip stays untouched.
    const drops = screen.getByRole('button', { name: 'Price drops' });
    expect(drops.getAttribute('aria-pressed')).toBe('false');
  });
});

// A deep link with a hood id absent from the loaded neighborhoods list must
// not silently filter to a dead id while the select shows "All".
describe('Listings stale hood deep link', () => {
  it('falls back to no hood filter once the neighborhoods list confirms the id is unknown', () => {
    useNeighborhoods.mockReturnValue({ data: [{ id: 1, name: 'Mission' }] });
    useListings.mockReturnValue({ data, isLoading: false, isError: false });
    render(
      <MemoryRouter initialEntries={['/listings?hood=999999']}>
        <Listings />
      </MemoryRouter>,
    );
    const select = screen.getByLabelText('Neighborhood') as HTMLSelectElement;
    expect(select.value).toBe('');
    const lastCall = useListings.mock.calls.at(-1);
    expect(lastCall?.[0]).toMatchObject({ hood: undefined });
  });

  it('keeps a hood id while the neighborhoods list has not loaded yet', () => {
    useNeighborhoods.mockReturnValue({ data: undefined });
    useListings.mockReturnValue({ data, isLoading: true, isError: false });
    render(
      <MemoryRouter initialEntries={['/listings?hood=4']}>
        <Listings />
      </MemoryRouter>,
    );
    const lastCall = useListings.mock.calls.at(-1);
    expect(lastCall?.[0]).toMatchObject({ hood: 4 });
  });
});
