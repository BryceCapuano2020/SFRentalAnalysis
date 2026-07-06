// Scam self-defense (Finding V5): a static explainer that's substantive from
// day one, plus a live ranked list of content-free rejection reason codes.

import { render, screen } from '@testing-library/react';
import { vi } from 'vitest';
import { ScamDefense } from './ScamDefense';
import type { ScamReasonsResponse } from '../api/types';

const { useScamReasons } = vi.hoisted(() => ({ useScamReasons: vi.fn() }));
vi.mock('../api/queries', () => ({ useScamReasons }));

describe('ScamDefense', () => {
  it('always renders the static self-defense checklist', () => {
    useScamReasons.mockReturnValue({ data: undefined, isLoading: false, isError: false });
    render(<ScamDefense />);
    expect(screen.getByText(/never wire money or pay a deposit sight-unseen/i)).toBeTruthy();
    expect(screen.getByText(/verify in person before any payment/i)).toBeTruthy();
  });

  it('reframes an empty reason-code list as tracking-since-launch', () => {
    useScamReasons.mockReturnValue({ data: undefined, isLoading: false, isError: false });
    render(<ScamDefense />);
    expect(screen.getByText(/tracking since launch — every rejection reason lands here/i)).toBeTruthy();
  });

  it('renders a humanized, count-ranked list once reasons accrue', () => {
    const data: ScamReasonsResponse = {
      reasons: [
        { reason_code: 'below_market_scam', count: 40 },
        { reason_code: 'wire_fraud', count: 12 },
      ],
    };
    useScamReasons.mockReturnValue({ data, isLoading: false, isError: false });
    render(<ScamDefense />);
    expect(screen.getByText('Below market scam')).toBeTruthy();
    expect(screen.getByText('Wire fraud')).toBeTruthy();
    expect(screen.getByText('40')).toBeTruthy();
    expect(
      screen.queryByText(/every rejection reason lands here as the gate runs/i),
    ).toBeNull();
  });
});
