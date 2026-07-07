// Cold-start reframe (Finding V5): time-to-delist data only exists once
// listings actually leave the market, which takes longer than a few days of
// tracking. This renders confident "tracking since launch" copy instead of a
// bare empty state.

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import { NegotiationClimate } from './NegotiationClimate';
import type { NegotiationResponse } from '../api/types';
import { DOM_CAVEAT, DOM_CAVEAT_SHORT } from '../utils/copy';

const { useNegotiation } = vi.hoisted(() => ({ useNegotiation: vi.fn() }));
vi.mock('../api/queries', () => ({ useNegotiation }));
vi.mock('../state/filters', () => ({ useFilters: () => ({ filters: {} }) }));

// InfoTip's optional "Learn more" link needs router context.
const renderNeg = () => render(<NegotiationClimate />, { wrapper: MemoryRouter });

const empty: NegotiationResponse = {
  time_to_delist: { by_beds: [], by_hood: [] },
};

describe('NegotiationClimate cold-start framing', () => {
  it('reframes empty time-to-delist charts as tracking-since-launch', () => {
    useNegotiation.mockReturnValue({ data: empty, isLoading: false, isError: false });
    renderNeg();
    const matches = screen.getAllByText(/tracking since launch — time-to-delist fills in/i);
    expect(matches.length).toBe(2); // by-beds + by-hood cards
  });

  it('drops the cold-start copy once delist history lands', () => {
    const full: NegotiationResponse = {
      time_to_delist: {
        by_beds: [{ beds: 1, median_days: 14, n: 12 }],
        by_hood: [{ neighborhood_id: 1, name: 'Sunset', median_days: 14, n: 12 }],
      },
    };
    useNegotiation.mockReturnValue({ data: full, isLoading: false, isError: false });
    renderNeg();
    expect(screen.queryByText(/tracking since launch/i)).toBeNull();
  });
});

// Caveat-fatigue guard: the by-beds and by-hood cards both surface the
// days-on-market understatement caveat, but only the first should state it
// in full — the second must point back to it instead of repeating the
// paragraph (Methodology stays the canonical full explanation).
describe('NegotiationClimate DOM caveat consolidation', () => {
  it('states the full caveat once and the short pointer once, not twice', () => {
    useNegotiation.mockReturnValue({ data: empty, isLoading: false, isError: false });
    renderNeg();
    expect(screen.getAllByText(DOM_CAVEAT).length).toBe(1);
    expect(screen.getAllByText(DOM_CAVEAT_SHORT).length).toBe(1);
  });
});
