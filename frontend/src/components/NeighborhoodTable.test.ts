import { render, screen, fireEvent } from '@testing-library/react';
import { createElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { hasWow, hoodHref, sortStats, NeighborhoodTable } from './NeighborhoodTable';
import type { NeighborhoodStat } from '../api/types';

const rows: NeighborhoodStat[] = [
  { neighborhood_id: 1, name: 'Bravo', median_rent: 3000, median_ppsf: 5, inventory: 10, wow_change: 0.01, n_this_week: 8, n_last_week: 9 },
  { neighborhood_id: 2, name: 'Alpha', median_rent: 4000, median_ppsf: 6, inventory: 5, wow_change: -0.02, n_this_week: 6, n_last_week: 7 },
  { neighborhood_id: 3, name: 'Charlie', median_rent: null, median_ppsf: 4, inventory: 20, wow_change: null, n_this_week: 0, n_last_week: 0 },
];

describe('sortStats', () => {
  it('sorts numeric desc with nulls last', () => {
    const out = sortStats(rows, 'median_rent', 'desc');
    expect(out.map((r) => r.neighborhood_id)).toEqual([2, 1, 3]);
  });

  it('keeps nulls last even when ascending', () => {
    const out = sortStats(rows, 'median_rent', 'asc');
    expect(out.map((r) => r.neighborhood_id)).toEqual([1, 2, 3]);
  });

  it('sorts strings ascending', () => {
    const out = sortStats(rows, 'name', 'asc');
    expect(out.map((r) => r.name)).toEqual(['Alpha', 'Bravo', 'Charlie']);
  });

  it('does not mutate input', () => {
    const before = rows.map((r) => r.neighborhood_id);
    sortStats(rows, 'inventory', 'desc');
    expect(rows.map((r) => r.neighborhood_id)).toEqual(before);
  });
});

describe('hasWow', () => {
  it('is true when any row has a WoW value', () => {
    expect(hasWow(rows)).toBe(true);
  });

  it('is false when every WoW is null (no prior week yet)', () => {
    const noWow = rows.map((r) => ({ ...r, wow_change: null }));
    expect(hasWow(noWow)).toBe(false);
  });
});

describe('hoodHref', () => {
  it('links to the neighborhood alone when no beds filter is active', () => {
    expect(hoodHref(3)).toBe('/listings?hood=3');
  });

  it('carries the beds range through to the drill-through target', () => {
    expect(hoodHref(3, { bedsMin: 1, bedsMax: 2 })).toBe(
      '/listings?hood=3&bmin=1&bmax=2',
    );
  });

  it('carries a studio (bedsMin=0) floor, not treating it as unset', () => {
    expect(hoodHref(3, { bedsMin: 0 })).toBe('/listings?hood=3&bmin=0');
  });
});

// Keyboard/AT basics (REVIEW.md #34): sortable headers must be operable
// without a mouse and announce their state via aria-sort.
describe('sortable headers', () => {
  it('reflects the active sort column via aria-sort and toggles on Enter', () => {
    render(createElement(MemoryRouter, null, createElement(NeighborhoodTable, { rows })));
    // aria-sort lives on the <th> (columnheader role); the click/keyboard
    // target is the nested <button>.
    const rent = screen.getByRole('button', { name: /^Median rent/ });
    const name = screen.getByRole('button', { name: /^Neighborhood/ });
    // Default sort is Median rent desc.
    expect(rent.closest('th')?.getAttribute('aria-sort')).toBe('descending');
    expect(name.closest('th')?.getAttribute('aria-sort')).toBe('none');

    fireEvent.keyDown(name, { key: 'Enter' });
    expect(name.closest('th')?.getAttribute('aria-sort')).toBe('ascending');
    expect(rent.closest('th')?.getAttribute('aria-sort')).toBe('none');
  });
});

// WoW must be gated/labeled per-weekly-bucket (n_this_week/n_last_week), not
// total inventory — mirrors the median_rent/$/sqft thin-sample dimming
// pattern but keyed on a different pair of counts.
describe('WoW cell thin-sample dimming', () => {
  const wowRows: NeighborhoodStat[] = [
    // Ample: both weeks >= THIN_SAMPLE(5) — shown, undimmed.
    { neighborhood_id: 10, name: 'Delta', median_rent: 3000, median_ppsf: 5, inventory: 20, wow_change: 0.04, n_this_week: 8, n_last_week: 9 },
    // Marginal: backend rendered a value (both weeks >= its floor of 3) but
    // below the frontend's THIN_SAMPLE(5) dimming bar — shown, dimmed.
    { neighborhood_id: 11, name: 'Echo', median_rent: 3200, median_ppsf: 5, inventory: 20, wow_change: 0.03, n_this_week: 3, n_last_week: 4 },
    // Thin: backend suppressed (n=1 each, below its own floor) — hidden (—), dimmed.
    { neighborhood_id: 12, name: 'Foxtrot', median_rent: 3400, median_ppsf: 5, inventory: 20, wow_change: null, n_this_week: 1, n_last_week: 1 },
  ];

  it('shows an undimmed WoW cell with an n tooltip when both weekly buckets are ample', () => {
    render(createElement(MemoryRouter, null, createElement(NeighborhoodTable, { rows: wowRows })));
    const td = screen.getByText('+4.0%').closest('td');
    expect(td?.getAttribute('title')).toBe('new listings: this week n=8, last week n=9');
    expect(td?.getAttribute('style') ?? '').not.toContain('faint');
  });

  it('dims a rendered WoW value when either weekly bucket is below the thin-sample bar', () => {
    render(createElement(MemoryRouter, null, createElement(NeighborhoodTable, { rows: wowRows })));
    const td = screen.getByText('+3.0%').closest('td');
    expect(td?.getAttribute('title')).toBe(
      'thin sample (new listings: this week n=3, last week n=4)',
    );
    expect(td?.getAttribute('style') ?? '').toContain('faint');
  });

  it('dims and captions a backend-suppressed (null) WoW cell with the thin counts', () => {
    render(createElement(MemoryRouter, null, createElement(NeighborhoodTable, { rows: wowRows })));
    const td = screen.getByText('—').closest('td');
    expect(td?.getAttribute('title')).toBe(
      'thin sample (new listings: this week n=1, last week n=1)',
    );
    expect(td?.getAttribute('style') ?? '').toContain('faint');
  });
});
