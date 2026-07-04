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
// of an ECharts panel at typical card heights.
export function ChartSkeleton({ height = 300 }: { height?: number }) {
  return (
    <div className="skel-chart" style={{ height }}>
      <Skeleton className="skel-chart-bars" height="100%" radius={2} />
    </div>
  );
}

// KPI tile: label-width line + a large value line, matching .metric layout.
export function KpiSkeleton() {
  return (
    <div className="skel-kpi">
      <Skeleton width="40%" height={11} />
      <Skeleton width="65%" height={24} />
    </div>
  );
}

// Table: header row + a handful of body rows, hairline-separated like `table`.
export function TableSkeleton({ rows = 6 }: { rows?: number }) {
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
