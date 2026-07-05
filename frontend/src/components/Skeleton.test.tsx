import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import {
  BlockSkeleton,
  ChartSkeleton,
  KpiSkeleton,
  Skeleton,
  TableSkeleton,
} from './Skeleton';

describe('Skeleton', () => {
  it('renders a shimmer block with the given size', () => {
    const { container } = render(<Skeleton width={80} height={20} />);
    const el = container.querySelector('.skel');
    expect(el).toBeTruthy();
    expect((el as HTMLElement).style.width).toBe('80px');
    expect((el as HTMLElement).style.height).toBe('20px');
  });

  it('renders the chart variant', () => {
    const { container } = render(<ChartSkeleton height={250} />);
    expect(container.querySelector('.skel-chart')).toBeTruthy();
    expect(container.querySelector('.skel')).toBeTruthy();
  });

  it('renders the kpi variant with label + value + sub lines', () => {
    const { container } = render(<KpiSkeleton />);
    const el = container.querySelector('.skel-kpi');
    expect(el).toBeTruthy();
    expect(el?.querySelectorAll('.skel').length).toBe(3);
  });

  it('renders the table variant with a header + row skeletons', () => {
    const { container } = render(<TableSkeleton rows={3} />);
    const el = container.querySelector('.skel-table');
    expect(el).toBeTruthy();
    // header + 3 rows
    expect(el?.querySelectorAll('.skel').length).toBe(4);
  });

  it('renders the block variant', () => {
    const { container } = render(<BlockSkeleton height={120} />);
    const el = container.querySelector('.skel');
    expect((el as HTMLElement).style.height).toBe('120px');
  });
});
