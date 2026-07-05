// Layout-matched loading placeholders — shimmer blocks sized to the content
// they stand in for, so data arriving doesn't shift the page (see index.css
// for the shimmer keyframes + `.skel*` base styles).

export function Skeleton({
  width = '100%',
  height = 14,
  radius,
  className = '',
}: {
  width?: number | string;
  height?: number | string;
  radius?: number | string;
  className?: string;
}) {
  return (
    <div
      className={`skel ${className}`.trim()}
      style={{ width, height, borderRadius: radius }}
    />
  );
}

// Chart panel: axis-ish baseline + a tall filled area, roughly the footprint
// of an ECharts panel at typical card heights. Default mirrors Chart's own
// default (260) — callers using a taller/shorter chart pass the same height
// here so the skeleton doesn't collapse/expand when data replaces it.
export function ChartSkeleton({ height = 260 }: { height?: number }) {
  return (
    <div className="skel-chart" style={{ height }}>
      <Skeleton className="skel-chart-bars" height="100%" radius={2} />
    </div>
  );
}

// KPI tile: label + value + sub lines, matching .metric layout — every real
// Stat renders a sub line too, so skipping it here under-reserves the tile
// (and, since metrics-strip wraps, shifts every section below on load).
export function KpiSkeleton() {
  return (
    <div className="skel-kpi">
      <Skeleton width="40%" height={11} />
      <Skeleton width="65%" height={24} />
      <Skeleton width="55%" height={12} />
    </div>
  );
}

// Table: header row + body rows, hairline-separated like `table`. Callers pass
// `rows` matching their real row count (page size, result cap, ...) so the
// skeleton reserves the same footprint the loaded table fills — otherwise a
// short placeholder lets the footer sit high, then shove down when rows land.
export function TableSkeleton({ rows = 10 }: { rows?: number }) {
  return (
    <div className="skel-table">
      <Skeleton width="100%" height={32} radius={2} />
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} width="100%" height={40} radius={2} />
      ))}
    </div>
  );
}

// Generic rectangular block — map canvases, panels, anything without a more
// specific shape.
export function BlockSkeleton({ height = 200 }: { height?: number | string }) {
  return <Skeleton width="100%" height={height} radius={2} />;
}
