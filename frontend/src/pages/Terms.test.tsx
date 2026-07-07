import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { Terms } from './Terms';

// Static page — wrapped in MemoryRouter only because it links to /methodology.
describe('Terms', () => {
  it('renders the terms heading and core disclaimers', () => {
    render(
      <MemoryRouter>
        <Terms />
      </MemoryRouter>,
    );
    expect(screen.getByRole('heading', { name: /terms of use/i })).toBeTruthy();
    expect(screen.getByText(/not affiliated with craigslist/i)).toBeTruthy();
    expect(screen.getByText(/never wire money/i)).toBeTruthy();
    expect(screen.getByText(/no scraping or bulk redistribution/i)).toBeTruthy();
    expect(screen.getByText(/liability is capped/i)).toBeTruthy();
    expect(screen.getByText(/california law applies/i)).toBeTruthy();
  });
});
