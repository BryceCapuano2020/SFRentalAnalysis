// Small presentational primitives shared across pages.

import type { ComponentType, ReactNode } from 'react';
import {
  BlockSkeleton,
  ChartSkeleton,
  KpiSkeleton,
  TableSkeleton,
} from './Skeleton';

export function Card({
  title,
  sub,
  span = 6,
  flush = false,
  children,
}: {
  title: string;
  sub?: ReactNode;
  span?: number;
  flush?: boolean;
  children: ReactNode;
}) {
  return (
    <section className={`card col-${span}${flush ? ' flush' : ''}`}>
      <div className="card-head">
        <div className="card-title">{title}</div>
        {sub != null && <div className="card-sub">{sub}</div>}
      </div>
      <div className="card-body">{children}</div>
    </section>
  );
}

// One open metric on the horizontal stat strip — no box, mono value.
export function Stat({
  label,
  value,
  sub,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
}) {
  return (
    <div className="metric">
      <div className="metric-label">{label}</div>
      <div className="metric-value">{value}</div>
      {sub != null && <div className="metric-sub">{sub}</div>}
    </div>
  );
}

const SKELETONS = {
  chart: ChartSkeleton,
  kpi: KpiSkeleton,
  table: TableSkeleton,
  block: BlockSkeleton,
} as const;

export type SkeletonShape = keyof typeof SKELETONS;
type SkeletonPropsFor<S extends SkeletonShape> = Parameters<(typeof SKELETONS)[S]>[0];

// unified loading / error / empty gate for query-driven content.
export function AsyncState<S extends SkeletonShape = 'block'>({
  isLoading,
  isError,
  isEmpty,
  emptyMessage = 'No data for this selection',
  skeleton,
  skeletonProps,
  children,
}: {
  isLoading: boolean;
  isError: boolean;
  isEmpty?: boolean;
  emptyMessage?: ReactNode; // contextual copy for the zero-result state
  skeleton?: S; // layout-matched loading placeholder
  // Real content's size (chart height, table row count, ...) so the
  // placeholder reserves the exact box the loaded content replaces it with.
  skeletonProps?: SkeletonPropsFor<S>;
  children: ReactNode;
}) {
  if (isLoading) {
    // Union of skeleton components' prop shapes doesn't collapse for JSX;
    // skeletonProps is already typed precisely for callers via S above.
    const Shape = SKELETONS[skeleton ?? ('block' as S)] as ComponentType<
      Record<string, unknown>
    >;
    return <Shape {...skeletonProps} />;
  }
  if (isError) return <div className="state err">Failed to load data</div>;
  if (isEmpty) return <div className="state">{emptyMessage}</div>;
  return <>{children}</>;
}
