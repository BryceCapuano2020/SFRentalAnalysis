import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Methodology } from './Methodology';

// Static disclosure page — no router/query context needed since it makes no
// API calls and renders no links.
describe('Methodology', () => {
  it('renders the disclosure heading and core scope/accuracy caveats', () => {
    render(<Methodology />);
    expect(
      screen.getByRole('heading', { name: /what this data is/i }),
    ).toBeTruthy();
    expect(screen.getByText(/not professional or financial advice/i)).toBeTruthy();
    expect(screen.getByText(/craigslist only/i)).toBeTruthy();
    expect(screen.getByText(/scam filtering skews medians upward/i)).toBeTruthy();
  });
});
