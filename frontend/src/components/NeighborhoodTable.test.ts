import { render, screen, fireEvent } from '@testing-library/react';
import { createElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { hasWow, hoodHref, sortStats, NeighborhoodTable } from './NeighborhoodTable';
import type { NeighborhoodStat } from '../api/types';

const rows: NeighborhoodStat[] = [
  { neighborhood_id: 1, name: 'Bravo', median_rent: 3000, median_ppsf: 5, inventory: 10, wow_change: 0.01 },
  { neighborhood_id: 2, name: 'Alpha', median_rent: 4000, median_ppsf: 6, inventory: 5, wow_change: -0.02 },
  { neighborhood_id: 3, name: 'Charlie', median_rent: null, median_ppsf: 4, inventory: 20, wow_change: null },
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

  it('carries the beds filter through to the drill-through target', () => {
    expect(hoodHref(3, 2)).toBe('/listings?hood=3&beds=2');
  });

  it('carries a studio (beds=0) filter, not treating it as unset', () => {
    expect(hoodHref(3, 0)).toBe('/listings?hood=3&beds=0');
  });
});

// Keyboard/AT basics (REVIEW.md #34): sortable headers must be operable
// without a mouse and announce their state via aria-sort.
describe('sortable headers', () => {
  it('reflects the active sort column via aria-sort and toggles on Enter', () => {
    render(createElement(MemoryRouter, null, createElement(NeighborhoodTable, { rows })));
    // Default sort is Median rent desc.
    const rent = screen.getByRole('button', { name: /^Median rent/ });
    expect(rent.getAttribute('aria-sort')).toBe('descending');
    const name = screen.getByRole('button', { name: /^Neighborhood/ });
    expect(name.getAttribute('aria-sort')).toBe('none');

    fireEvent.keyDown(name, { key: 'Enter' });
    expect(name.getAttribute('aria-sort')).toBe('ascending');
    expect(rent.getAttribute('aria-sort')).toBe('none');
  });
});
