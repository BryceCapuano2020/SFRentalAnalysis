// Scam-rate hero: the dashboard's value prop must read correctly even when
// the percentage hasn't loaded yet or the fetch failed — only the figure is
// an async token, never the sentence around it.

import { render, screen } from '@testing-library/react';
import { ScamHero } from './ScamHero';

describe('ScamHero', () => {
  it('renders the static value-prop sentence while the percentage loads', () => {
    render(<ScamHero scamPct={null} isLoading={true} escapeOneInN={null} />);
    expect(
      screen.getByText(/of new Craigslist SF listings are scams/i),
    ).toBeTruthy();
    expect(screen.getByText(/always verify in person, never wire money/i)).toBeTruthy();
  });

  it('renders the static value-prop sentence when the fetch errors or returns null', () => {
    render(<ScamHero scamPct={null} isLoading={false} escapeOneInN={null} />);
    expect(
      screen.getByText(/of new Craigslist SF listings are scams/i),
    ).toBeTruthy();
    expect(screen.getByText('—')).toBeTruthy();
    expect(screen.getByText(/always verify in person, never wire money/i)).toBeTruthy();
  });

  it('shows the percentage and honest escape-rate caveat once loaded', () => {
    render(<ScamHero scamPct="47%" isLoading={false} escapeOneInN={20} />);
    expect(screen.getByText('47%')).toBeTruthy();
    expect(
      screen.getByText(/about 1 in 20 listings we pass still gets flagged later/i),
    ).toBeTruthy();
  });
});
