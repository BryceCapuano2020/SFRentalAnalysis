import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Methodology } from './Methodology';

describe('Methodology', () => {
  it('renders the heading and a short definition list', () => {
    render(<Methodology />);
    expect(screen.getByRole('heading', { name: 'Methodology' })).toBeTruthy();
    expect(screen.getByText('Median rent')).toBeTruthy();
    expect(screen.getAllByRole('definition').length).toBeGreaterThanOrEqual(6);
    expect(screen.getByText('Middle asking price of all units.')).toBeTruthy();
    expect(screen.queryByText(/scam/i)).toBeNull();
  });
});
