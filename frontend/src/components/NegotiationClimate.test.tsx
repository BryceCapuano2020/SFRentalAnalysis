import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import { NegotiationClimate } from './NegotiationClimate';
import type { NegotiationResponse } from '../api/types';

const { useNegotiation } = vi.hoisted(() => ({ useNegotiation: vi.fn() }));
vi.mock('../api/queries', () => ({ useNegotiation }));
vi.mock('../state/filters', () => ({ useFilters: () => ({ filters: {} }) }));

const renderNeg = () => render(<NegotiationClimate />, { wrapper: MemoryRouter });

const empty: NegotiationResponse = {
  time_to_delist: { by_beds: [], by_hood: [] },
};

describe('NegotiationClimate', () => {
  it('shows a plain empty state in both cards', () => {
    useNegotiation.mockReturnValue({ data: empty, isLoading: false, isError: false });
    renderNeg();
    expect(screen.getAllByText('No data').length).toBe(2);
  });

  it('shows no explanatory copy or info tips', () => {
    const full: NegotiationResponse = {
      time_to_delist: {
        by_beds: [{ beds: 1, median_days: 14, n: 12 }],
        by_hood: [{ neighborhood_id: 1, name: 'Sunset', median_days: 14, n: 12 }],
      },
    };
    useNegotiation.mockReturnValue({ data: full, isLoading: false, isError: false });
    renderNeg();
    expect(screen.queryByText('No data')).toBeNull();
    expect(screen.queryByRole('tooltip')).toBeNull();
    expect(screen.queryByText(/delisting/i)).toBeNull();
  });
});
