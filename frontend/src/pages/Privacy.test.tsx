import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Privacy } from './Privacy';

// Static disclosure page — no router/query context needed since it makes no
// API calls (the only link is a plain mailto:).
describe('Privacy', () => {
  it('renders the privacy heading and core data-handling claims', () => {
    render(<Privacy />);
    expect(screen.getByRole('heading', { name: /^privacy$/i })).toBeTruthy();
    expect(screen.getByText(/no analytics or ad trackers/i)).toBeTruthy();
    expect(screen.getByText(/rounded to roughly 110/i)).toBeTruthy();
    expect(
      screen.getByText(/doesn.t collect structured contact fields/i)
    ).toBeTruthy();
    expect(screen.getByText(/deleted after roughly 365 days/i)).toBeTruthy();
  });
});
