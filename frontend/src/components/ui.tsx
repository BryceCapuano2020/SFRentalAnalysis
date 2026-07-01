// Small presentational primitives shared across pages.

import type { ReactNode } from 'react';

export function Card({
  title,
  sub,
  span = 6,
  children,
}: {
  title: string;
  sub?: ReactNode;
  span?: number;
  children: ReactNode;
}) {
  return (
    <section className={`card col-${span}`}>
      <div className="card-head">
        <div className="card-title">{title}</div>
        {sub != null && <div className="card-sub">{sub}</div>}
      </div>
      <div className="card-body">{children}</div>
    </section>
  );
}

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
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {sub != null && <div className="stat-sub">{sub}</div>}
    </div>
  );
}

// unified loading / error / empty gate for query-driven content.
export function AsyncState({
  isLoading,
  isError,
  isEmpty,
  children,
}: {
  isLoading: boolean;
  isError: boolean;
  isEmpty?: boolean;
  children: ReactNode;
}) {
  if (isLoading) return <div className="state">Loading…</div>;
  if (isError) return <div className="state err">Failed to load data</div>;
  if (isEmpty) return <div className="state">No data for this selection</div>;
  return <>{children}</>;
}
