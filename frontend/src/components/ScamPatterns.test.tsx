// Top scam patterns caught (Finding V5): a live ranked list of content-free
// rejection reason codes.

import { render, screen } from '@testing-library/react';
import { vi } from 'vitest';
import { ScamPatterns } from './ScamPatterns';
import type { ScamReasonsResponse } from '../api/types';

const { useScamReasons } = vi.hoisted(() => ({ useScamReasons: vi.fn() }));
vi.mock('../api/queries', () => ({ useScamReasons }));

describe('ScamPatterns', () => {
  it('reframes an empty reason-code list as tracking-since-launch', () => {
    useScamReasons.mockReturnValue({ data: undefined, isLoading: false, isError: false });
    render(<ScamPatterns />);
    expect(screen.getByText(/tracking since launch — every rejection reason lands here/i)).toBeTruthy();
    expect(screen.queryByText(/before you wire a dollar/i)).toBeNull();
  });

  it('renders a humanized, count-ranked list once reasons accrue', () => {
    const data: ScamReasonsResponse = {
      reasons: [
        { reason_code: 'below_market_scam', count: 40 },
        { reason_code: 'wire_fraud', count: 12 },
      ],
    };
    useScamReasons.mockReturnValue({ data, isLoading: false, isError: false });
    render(<ScamPatterns />);
    expect(screen.getByText('Below market scam')).toBeTruthy();
    expect(screen.getByText('Wire fraud')).toBeTruthy();
    expect(screen.getByText('40')).toBeTruthy();
    expect(
      screen.queryByText(/every rejection reason lands here as the gate runs/i),
    ).toBeNull();
    expect(screen.queryByText(/before you wire a dollar/i)).toBeNull();
  });
});
