// Small presentational primitives shared across pages.

import type { ReactNode } from 'react';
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

// unified loading / error / empty gate for query-driven content.
export function AsyncState({
  isLoading,
  isError,
  isEmpty,
  emptyMessage = 'No data for this selection',
  skeleton = 'block',
  children,
}: {
  isLoading: boolean;
  isError: boolean;
  isEmpty?: boolean;
  emptyMessage?: ReactNode; // contextual copy for the zero-result state
  skeleton?: SkeletonShape; // layout-matched loading placeholder
  children: ReactNode;
}) {
  if (isLoading) {
    const Shape = SKELETONS[skeleton];
    return <Shape />;
  }
  if (isError) return <div className="state err">Failed to load data</div>;
  if (isEmpty) return <div className="state">{emptyMessage}</div>;
  return <>{children}</>;
}
