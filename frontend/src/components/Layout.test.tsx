import { render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { Layout } from './Layout';

const { useLastRun } = vi.hoisted(() => ({ useLastRun: vi.fn() }));
vi.mock('../api/queries', () => ({ useLastRun }));

function renderLayout() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<div>home</div>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

describe('Layout primary nav', () => {
  it('includes Methodology alongside the core sections', () => {
    useLastRun.mockReturnValue({ data: null, isLoading: false, isError: false });
    renderLayout();
    const nav = within(screen.getByRole('navigation'));
    expect(
      ['Dashboard', 'Budget', 'Listings', 'Gone', 'Map', 'Methodology'].map(
        (name) => nav.getByRole('link', { name }).getAttribute('href'),
      ),
    ).toEqual(['/', '/budget', '/listings', '/gone', '/map', '/methodology']);
  });
});

describe('Layout footer', () => {
  it('links to the Terms and Privacy pages alongside Methodology', () => {
    useLastRun.mockReturnValue({ data: null, isLoading: false, isError: false });
    renderLayout();
    const footer = within(screen.getByRole('contentinfo'));
    expect(footer.getByRole('link', { name: 'Methodology' }).getAttribute('href')).toBe(
      '/methodology',
    );
    expect(footer.getByRole('link', { name: 'Terms' }).getAttribute('href')).toBe('/terms');
    expect(footer.getByRole('link', { name: 'Privacy' }).getAttribute('href')).toBe('/privacy');
  });
});
