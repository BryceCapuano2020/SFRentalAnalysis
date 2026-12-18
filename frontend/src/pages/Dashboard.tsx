// Dashboard: global filters drive trend, comparison, velocity, rent-by-beds,
// inventory and repost views (DESIGN.md §9).

import { useMemo } from 'react';
import { Chart } from '../components/Chart';
import { FilterBar } from '../components/FilterBar';
import { MarketPulse } from '../components/MarketPulse';
import { NegotiationClimate } from '../components/NegotiationClimate';
import { NeighborhoodTable } from '../components/NeighborhoodTable';
import { KpiSkeleton } from '../components/Skeleton';
import { AsyncState, Card, Stat } from '../components/ui';
import {
  inventoryOption,
  rentByBedsOption,
  repostsOption,
  trendOption,
  velocityOption,
} from '../components/charts/options';
import {
  useInventory,
  useNeighborhoodStats,
  useRentByBeds,
  useReposts,
  useTrends,
  useVelocity,
} from '../api/queries';
import { useFilters } from '../state/filters';
import { fmtInt, fmtUsd } from '../utils/format';
import { bedsRangeLabel } from '../utils/format';

// All-sizes medians blend studios..3BR+, so an unscoped filter reads high;
// label the scope up front so the KPI can't be mistaken for a typical unit.
export function medianScopeLabel(
  min: number | undefined,
  max: number | undefined,
): string {
  return bedsRangeLabel(min, max);
}

export function Dashboard() {
  const { filters } = useFilters();
  const statFilter = {
    hood: filters.hood,
    beds_min: filters.bedsMin,
    beds_max: filters.bedsMax,
    window: filters.window,
  };

  const trends = useTrends(statFilter);
  const stats = useNeighborhoodStats();
  const velocity = useVelocity(statFilter);
  // Rent-by-beds shows ALL bed counts (hood + window only, no beds filter).
  const rentByBeds = useRentByBeds({ hood: filters.hood, window: filters.window });
  // Chart = all-beds inventory (hood only); KPIs = hood + beds scope.
  const inventoryChart = useInventory({ hood: filters.hood });
  const inventoryKpi = useInventory({
    hood: filters.hood,
    beds_min: filters.bedsMin,
    beds_max: filters.bedsMax,
  });
  const reposts = useReposts(filters.window);

  const bedsFiltered =
    filters.bedsMin !== undefined || filters.bedsMax !== undefined;
  const totalInventory =
    inventoryKpi.data?.counts.reduce((s, c) => s + c.count, 0) ?? null;
  // True median of active prices under the current hood/beds filter.
  const medianRent = inventoryKpi.data?.median_rent ?? null;
  const medianDom = velocity.data?.median_dom ?? null;
  const domN = velocity.data?.n;
  // Data is a couple days old, so 0d reads as broken; show the first bucket.
  const domLabel =
    medianDom == null ? '—' : medianDom === 0 ? '0-3d' : `${medianDom}d`;
  const domSub = domN != null ? `n=${domN}` : null;
  const kpiLoading = inventoryKpi.isLoading || velocity.isLoading;

  // Chart.tsx passes notMerge, so a new option object tears down and rebuilds
  // the whole ECharts instance — memoize on the underlying data so parent
  // re-renders (filters, KPI polling, etc.) don't force needless rebuilds.
  const trendChartOption = useMemo(
    () => trends.data && trendOption(trends.data),
    [trends.data],
  );
  const inventoryChartOption = useMemo(
    () => inventoryChart.data && inventoryOption(inventoryChart.data),
    [inventoryChart.data],
  );
  const rentByBedsChartOption = useMemo(
    () => rentByBeds.data && rentByBedsOption(rentByBeds.data),
    [rentByBeds.data],
  );
  const velocityChartOption = useMemo(
    () => velocity.data && velocityOption(velocity.data),
    [velocity.data],
  );
  const repostsChartOption = useMemo(
    () => reposts.data && repostsOption(reposts.data),
    [reposts.data],
  );

  return (
    <div>
      <h1 className="page-title">Market Overview</h1>

      <FilterBar />

      <section className="section section-first">
        <div className="section-head">
          <h2 className="section-title">Overview</h2>
        </div>

        <div className="metrics-strip">
          {kpiLoading ? (
            Array.from({ length: 3 }, (_, i) => (
              <div className="metric" key={i}>
                <KpiSkeleton />
              </div>
            ))
          ) : (
            <>
              <Stat
                label="Median rent"
                value={fmtUsd(medianRent)}
                sub={medianScopeLabel(filters.bedsMin, filters.bedsMax)}
              />
              <Stat
                label="Active inventory"
                value={fmtInt(totalInventory)}
                sub="listings"
              />
              <Stat
                label="Days on market"
                value={domLabel}
                sub={domSub}
              />
            </>
          )}
        </div>

        <div className="grid">
          <Card
            title="Rent trend"
            sub="median, p25 to p75"
            span={8}
          >
            <AsyncState
              isLoading={trends.isLoading}
              isError={trends.isError}
              isEmpty={!trends.data?.series.length}
              skeleton="chart"
              skeletonProps={{ height: 300 }}
            >
              {trendChartOption && (
                <Chart
                  option={trendChartOption}
                  height={300}
                  ariaLabel="Median rent trend over time, with p25 to p75 band"
                />
              )}
            </AsyncState>
          </Card>

          <Card
            title="Inventory by beds"
            sub={bedsFiltered ? 'all beds' : undefined}
            span={4}
          >
            <AsyncState
              isLoading={inventoryChart.isLoading}
              isError={inventoryChart.isError}
              isEmpty={!inventoryChart.data?.counts.length}
              skeleton="chart"
              skeletonProps={{ height: 300 }}
            >
              {inventoryChartOption && (
                <Chart
                  option={inventoryChartOption}
                  height={300}
                  ariaLabel="Active listing inventory by bedroom count"
                />
              )}
            </AsyncState>
          </Card>
        </div>
      </section>

      <section className="section">
        <div className="section-head">
          <h2 className="section-title">Neighborhoods</h2>
        </div>

        <div className="grid">
          <Card
            title="Neighborhood comparison"
            span={8}
            flush
          >
            <AsyncState
              isLoading={stats.isLoading}
              isError={stats.isError}
              isEmpty={!stats.data?.length}
              skeleton="table"
              // Neighborhoods carrying active listings today (of 41 total).
              skeletonProps={{ rows: 16 }}
            >
              {stats.data && (
                <NeighborhoodTable
                  rows={stats.data}
                  selectedHood={filters.hood}
                  bedsMin={filters.bedsMin}
                  bedsMax={filters.bedsMax}
                />
              )}
            </AsyncState>
          </Card>

          <Card
            title="Rent per bedroom"
            sub={bedsFiltered ? 'per BR, all beds' : 'per BR'}
            span={4}
          >
            <AsyncState
              isLoading={rentByBeds.isLoading}
              isError={rentByBeds.isError}
              isEmpty={!rentByBeds.data?.rows.length}
              skeleton="chart"
              skeletonProps={{ height: 300 }}
            >
              {rentByBedsChartOption && (
                <Chart
                  option={rentByBedsChartOption}
                  height={300}
                  ariaLabel="Median rent per bedroom (rent ÷ beds) by bed count, with p25–p75 range"
                />
              )}
            </AsyncState>
          </Card>
        </div>
      </section>

      <MarketPulse />

      <NegotiationClimate />

      <section className="section">
        <div className="section-head">
          <h2 className="section-title">Market activity</h2>
        </div>

        <div className="grid">
          <Card
            title="Market velocity"
            sub={medianDom == null ? '' : `median ${domLabel}`}
            span={6}
          >
            <AsyncState
              isLoading={velocity.isLoading}
              isError={velocity.isError}
              isEmpty={!velocity.data?.distribution.some((d) => d.count > 0)}
              skeleton="chart"
            >
              {velocityChartOption && (
                <Chart
                  option={velocityChartOption}
                  height={260}
                  ariaLabel="Market velocity: days-on-market distribution"
                />
              )}
            </AsyncState>
          </Card>

          <Card title="Reposts" sub="SF-wide" span={6}>
            <AsyncState
              isLoading={reposts.isLoading}
              isError={reposts.isError}
              isEmpty={!reposts.data?.events.some((e) => e.reposts > 0)}
              skeleton="chart"
            >
              {repostsChartOption && (
                <Chart
                  option={repostsChartOption}
                  height={260}
                  ariaLabel="Reposts over time, SF-wide"
                />
              )}
            </AsyncState>
          </Card>
        </div>
      </section>
    </div>
  );
}
