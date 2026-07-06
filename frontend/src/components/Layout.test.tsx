import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { Layout } from './Layout';

const { useLastRun } = vi.hoisted(() => ({ useLastRun: vi.fn() }));
vi.mock('../api/queries', () => ({ useLastRun }));

describe('Layout footer', () => {
  it('links to the Terms and Privacy pages alongside Methodology', () => {
    useLastRun.mockReturnValue({ data: null, isLoading: false, isError: false });
    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<div>home</div>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByRole('link', { name: 'Methodology' }).getAttribute('href')).toBe(
      '/methodology',
    );
    expect(screen.getByRole('link', { name: 'Terms' }).getAttribute('href')).toBe('/terms');
    expect(screen.getByRole('link', { name: 'Privacy' }).getAttribute('href')).toBe('/privacy');
  });
});
