// The choropleth's fill color ramp has no non-mouse equivalent — hover-only
// median rents are invisible to touch/keyboard/screen-reader users (REVIEW.md
// a11y gap). This covers the always-available fallback table that carries the
// same neighborhood -> median data the map fetches for its fill layer.
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { hoodDrillthroughParams, MapView } from './MapView';
import type { HoodCollection } from '../api/types';

// maplibre-gl needs a real WebGL canvas; jsdom has none. Stub just the surface
// MapView touches so its map-init effect no-ops instead of throwing — the
// fallback table under test is plain React, independent of the map instance.
vi.mock('maplibre-gl', () => {
  class FakeMap {
    on(event: string, a: unknown) {
      if (event === 'load') (a as () => void)();
      return this;
    }
    addControl() { return this; }
    addSource() { return this; }
    addLayer() { return this; }
    getSource() { return { setData: vi.fn() }; }
    getCanvas() { return { style: {} }; }
    setPaintProperty() {}
    setLayoutProperty() {}
    queryRenderedFeatures() { return []; }
    remove() {}
  }
  class FakePopup {
    setLngLat() { return this; }
    setHTML() { return this; }
    addTo() { return this; }
    remove() {}
  }
  return {
    default: {
      Map: FakeMap,
      Popup: FakePopup,
      NavigationControl: class {},
      AttributionControl: class {},
    },
  };
});

const { useListingsGeo, useNeighborhoodsGeo } = vi.hoisted(() => ({
  useListingsGeo: vi.fn(),
  useNeighborhoodsGeo: vi.fn(),
}));
vi.mock('../api/queries', () => ({ useListingsGeo, useNeighborhoodsGeo }));

const hoods: HoodCollection = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: { type: 'Polygon', coordinates: [] },
      properties: { id: 1, name: 'Mission', median_rent: 3400, inventory: 12 },
    },
    {
      type: 'Feature',
      geometry: { type: 'Polygon', coordinates: [] },
      properties: { id: 2, name: 'Bayview', median_rent: null, inventory: 1 },
    },
  ],
};

describe('hoodDrillthroughParams', () => {
  it('carries the beds range and price using the Listings page keys (bmin/bmax/min/max)', () => {
    const qs = hoodDrillthroughParams(1, {
      beds_min: 1,
      beds_max: 2,
      min_price: 1500,
      max_price: 4000,
    });
    expect(qs).toBe('hood=1&bmin=1&bmax=2&min=1500&max=4000');
  });

  it('omits price params when unset', () => {
    const qs = hoodDrillthroughParams(1, {});
    expect(qs).toBe('hood=1');
  });

  it('carries only whichever price bound is set', () => {
    expect(hoodDrillthroughParams(1, { max_price: 3000 })).toBe('hood=1&max=3000');
    expect(hoodDrillthroughParams(1, { min_price: 2000 })).toBe('hood=1&min=2000');
  });
});

describe('MapView neighborhood-median fallback', () => {
  it('renders a keyboard-reachable table with each neighborhood and its median', () => {
    useListingsGeo.mockReturnValue({ data: [], isLoading: false, isError: false });
    useNeighborhoodsGeo.mockReturnValue({ data: hoods });

    render(
      <MemoryRouter initialEntries={['/map']}>
        <MapView />
      </MemoryRouter>,
    );

    const summary = screen.getByText('Neighborhood median rents (table)');
    expect(summary.tagName).toBe('SUMMARY');

    const table = screen.getByRole('table');
    const missionRow = screen.getByText('Mission').closest('tr');
    expect(missionRow).not.toBeNull();
    expect(missionRow!.textContent).toContain('$3,400/mo');
    expect(table.textContent).toContain('Mission');
  });

  it('renders nulled (below sample-floor) neighborhoods honestly, not as $0', () => {
    useListingsGeo.mockReturnValue({ data: [], isLoading: false, isError: false });
    useNeighborhoodsGeo.mockReturnValue({ data: hoods });

    render(
      <MemoryRouter initialEntries={['/map']}>
        <MapView />
      </MemoryRouter>,
    );

    const bayviewRow = screen.getByText('Bayview').closest('tr');
    expect(bayviewRow).not.toBeNull();
    expect(bayviewRow!.textContent).toContain('Too few comps');
    expect(bayviewRow!.textContent).not.toContain('$0');
  });

  it('omits the fallback table when there is no neighborhood data yet', () => {
    useListingsGeo.mockReturnValue({ data: [], isLoading: false, isError: false });
    useNeighborhoodsGeo.mockReturnValue({ data: undefined });

    render(
      <MemoryRouter initialEntries={['/map']}>
        <MapView />
      </MemoryRouter>,
    );

    expect(screen.queryByText('Neighborhood median rents (table)')).toBeNull();
  });
});
