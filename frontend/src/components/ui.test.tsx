import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AsyncState } from './ui';

describe('AsyncState', () => {
  it('shows a block skeleton by default while loading', () => {
    const { container } = render(
      <AsyncState isLoading isError={false}>
        <div>content</div>
      </AsyncState>,
    );
    expect(container.querySelector('.skel')).toBeTruthy();
    expect(screen.queryByText('content')).toBeNull();
  });

  it('shows the requested skeleton shape while loading', () => {
    const { container } = render(
      <AsyncState isLoading isError={false} skeleton="table">
        <div>content</div>
      </AsyncState>,
    );
    expect(container.querySelector('.skel-table')).toBeTruthy();
  });

  it('renders children once loaded', () => {
    render(
      <AsyncState isLoading={false} isError={false}>
        <div>content</div>
      </AsyncState>,
    );
    expect(screen.getByText('content')).toBeTruthy();
  });

  it('still renders the error state', () => {
    render(
      <AsyncState isLoading={false} isError>
        <div>content</div>
      </AsyncState>,
    );
    expect(screen.getByText('Failed to load data')).toBeTruthy();
  });

  it('falls back to a generic empty message by default', () => {
    render(
      <AsyncState isLoading={false} isError={false} isEmpty>
        <div>content</div>
      </AsyncState>,
    );
    expect(screen.getByText('No data for this selection')).toBeTruthy();
  });

  it('renders contextual copy when emptyMessage is provided', () => {
    render(
      <AsyncState
        isLoading={false}
        isError={false}
        isEmpty
        emptyMessage="Tracking since launch — check back soon."
      >
        <div>content</div>
      </AsyncState>,
    );
    expect(screen.getByText('Tracking since launch — check back soon.')).toBeTruthy();
  });
});
