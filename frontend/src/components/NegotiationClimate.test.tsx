// Cold-start reframe (Finding V5): time-to-delist and cut-watch data only
// exist once listings actually leave the market or get cut, which takes
// longer than a few days of tracking. These render confident "tracking since
// launch" copy instead of a bare empty state.

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import { NegotiationClimate } from './NegotiationClimate';
import type { NegotiationResponse } from '../api/types';

const { useNegotiation } = vi.hoisted(() => ({ useNegotiation: vi.fn() }));
vi.mock('../api/queries', () => ({ useNegotiation }));
vi.mock('../state/filters', () => ({ useFilters: () => ({ filters: {} }) }));

// InfoTip's optional "Learn more" link needs router context.
const renderNeg = () => render(<NegotiationClimate />, { wrapper: MemoryRouter });

const empty: NegotiationResponse = {
  time_to_delist: { by_beds: [], by_hood: [] },
  days_to_first_cut: { median_days: null, n: 0 },
  cut_depth: [],
  biggest_active_cuts: [],
};

describe('NegotiationClimate cold-start framing', () => {
  it('reframes empty time-to-delist charts as tracking-since-launch', () => {
    useNegotiation.mockReturnValue({ data: empty, isLoading: false, isError: false });
    renderNeg();
    const matches = screen.getAllByText(/tracking since launch — time-to-delist fills in/i);
    expect(matches.length).toBe(2); // by-beds + by-hood cards
  });

  it('reframes the cut-watch empty state with the same anchor phrase', () => {
    useNegotiation.mockReturnValue({ data: empty, isLoading: false, isError: false });
    renderNeg();
    expect(screen.getByText(/tracking since launch — no price cuts observed yet/i)).toBeTruthy();
  });

  it('drops the cold-start copy once delist/cut history lands', () => {
    const full: NegotiationResponse = {
      time_to_delist: {
        by_beds: [{ beds: 1, median_days: 14, n: 12 }],
        by_hood: [{ neighborhood_id: 1, name: 'Sunset', median_days: 14, n: 12 }],
      },
      days_to_first_cut: { median_days: 5, n: 3 },
      cut_depth: [{ min: 0, max: 0.05, count: 3 }],
      biggest_active_cuts: [],
    };
    useNegotiation.mockReturnValue({ data: full, isLoading: false, isError: false });
    renderNeg();
    expect(screen.queryByText(/tracking since launch/i)).toBeNull();
  });
});
