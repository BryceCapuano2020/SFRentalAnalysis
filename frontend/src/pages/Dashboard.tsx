// Dashboard: global filters drive trend, comparison, velocity, rent-by-beds,
// inventory and scam-rate views (DESIGN.md §9).

import { useMemo } from 'react';
import { Link } from 'react-router-dom';
import { Chart } from '../components/Chart';
import { FilterBar } from '../components/FilterBar';
import { InfoTip } from '../components/InfoTip';
import { MarketPulse } from '../components/MarketPulse';
import { NegotiationClimate } from '../components/NegotiationClimate';
import { NeighborhoodTable } from '../components/NeighborhoodTable';
import { ScamHero } from '../components/ScamHero';
import { ScamPatterns } from '../components/ScamPatterns';
import { KpiSkeleton } from '../components/Skeleton';
import { AsyncState, Card, Stat } from '../components/ui';
import {
  inventoryOption,
  rentByBedsOption,
  repostsOption,
  scamRateOption,
  trendOption,
  velocityOption,
} from '../components/charts/options';
import {
  useGateAccuracy,
  useInventory,
  useNeighborhoodStats,
  useRentByBeds,
  useReposts,
  useScamRate,
  useTrends,
  useVelocity,
} from '../api/queries';
import { useFilters } from '../state/filters';
import { DOM_CAVEAT, DOM_CAVEAT_SHORT, SINCE_LAUNCH } from '../utils/copy';
import { fmtInt, fmtPct, fmtUsd } from '../utils/format';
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
  const scam = useScamRate(filters.window);
  const gateAccuracy = useGateAccuracy();
  const reposts = useReposts(filters.window);

  const bedsFiltered =
    filters.bedsMin !== undefined || filters.bedsMax !== undefined;
  const scamPct = scam.data ? fmtPct(scam.data.overall_rate) : null;
  // Honest counterweight to the headline: of what we DO pass, how much still
  // slips through and gets caught later (backend gate_accuracy's M1 rate).
  const escapeRate = gateAccuracy.data?.m1_escape_rate ?? null;
  const escapeOneInN = escapeRate ? Math.round(1 / escapeRate) : null;
  const totalInventory =
    inventoryKpi.data?.counts.reduce((s, c) => s + c.count, 0) ?? null;
  // True median of active prices under the current hood/beds filter.
  const medianRent = inventoryKpi.data?.median_rent ?? null;
  const medianDom = velocity.data?.median_dom ?? null;
  const domN = velocity.data?.n;
  // Data is a couple days old, so 0d reads as broken; show the first bucket.
  const domLabel =
    medianDom == null ? '—' : medianDom === 0 ? '0-3d' : `${medianDom}d`;
  const domSub =
    (medianDom === 0 ? 'newest bucket (0-3d)' : 'median time to delist') +
    (domN != null ? ` · n=${domN}` : '');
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
  const scamRateChartOption = useMemo(
    () => scam.data && scamRateOption(scam.data),
    [scam.data],
  );
  const repostsChartOption = useMemo(
    () => reposts.data && repostsOption(reposts.data),
    [reposts.data],
  );

  return (
    <div>
      <h1 className="page-title">Market Overview</h1>
      <p className="page-desc">
        SF rental market analytics from Craigslist — medians, reposts,
        days on market, and neighborhood trends.{' '}
        <Link to="/budget">Budget</Link> ·{' '}
        <Link to="/listings">Listings</Link>
      </p>

      <FilterBar />

      <ScamHero
        scamPct={scamPct}
        isLoading={scam.isLoading}
        escapeOneInN={escapeOneInN}
      />

      <section className="section section-first">
        <div className="section-head">
          <div className="eyebrow">Overview</div>
          <h2 className="section-title">Where rents stand today</h2>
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
                sub={`${medianScopeLabel(filters.bedsMin, filters.bedsMax)} · Craigslist sub-market`}
              />
              <Stat
                label="Active inventory"
                value={fmtInt(totalInventory)}
                sub="listings on market"
              />
              <Stat
                label="Days on market"
                value={domLabel}
                sub={
                  <>
                    {domSub}
                    <InfoTip label="Why might this run low?" to="/methodology">
                      {DOM_CAVEAT}
                    </InfoTip>
                  </>
                }
              />
            </>
          )}
        </div>

        <div className="grid">
          <Card
            title="Rent trend"
            sub={
              <>
                median with p25–p75 band
                <InfoTip label="Why does the trend move?">
                  Early-window movement can reflect our growing coverage, not
                  the market — read short-window slopes cautiously.
                </InfoTip>
              </>
            }
            span={8}
          >
            <AsyncState
              isLoading={trends.isLoading}
              isError={trends.isError}
              isEmpty={!trends.data?.series.length}
              emptyMessage={`${SINCE_LAUNCH} — the rent trend fills in as daily snapshots accumulate. Check back soon.`}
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
            sub={bedsFiltered ? 'active listings · all beds' : 'active listings'}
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
          <div className="eyebrow">Neighborhoods</div>
          <h2 className="section-title">How neighborhoods compare</h2>
        </div>

        <div className="grid">
          <Card
            title="Neighborhood comparison"
            sub={
              filters.hood
                ? 'all neighborhoods · selection highlighted'
                : 'click a column to sort'
            }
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
            sub={
              bedsFiltered
                ? 'per BR · median · p25–p75 · all beds'
                : 'per BR · median · p25–p75'
            }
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
          <div className="eyebrow">Market Activity</div>
          <h2 className="section-title">How fast the market moves</h2>
        </div>

        <div className="grid">
          <Card
            title="Market velocity"
            sub={
              <>
                {medianDom == null
                  ? ''
                  : medianDom === 0
                    ? 'median 0-3d on market'
                    : `median ${medianDom}d on market`}
                <InfoTip label="Why might this run low?" to="/methodology">
                  {DOM_CAVEAT_SHORT}
                </InfoTip>
              </>
            }
            span={6}
          >
            <AsyncState
              isLoading={velocity.isLoading}
              isError={velocity.isError}
              isEmpty={!velocity.data?.distribution.some((d) => d.count > 0)}
              emptyMessage={`${SINCE_LAUNCH} — time-on-market fills in as listings begin to delist. Check back soon.`}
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

          <Card
            title="Scam-rate trend"
            sub={scam.data ? `avg ${scamPct} · SF-wide` : 'SF-wide'}
            span={6}
          >
            <AsyncState
              isLoading={scam.isLoading}
              isError={scam.isError}
              skeleton="chart"
            >
              {scamRateChartOption && (
                <Chart
                  option={scamRateChartOption}
                  height={260}
                  ariaLabel="Scam-rate trend over time, SF-wide"
                />
              )}
            </AsyncState>
          </Card>

          <ScamPatterns />

          <Card title="Reposts" sub="SF-wide" span={6}>
            <AsyncState
              isLoading={reposts.isLoading}
              isError={reposts.isError}
              isEmpty={!reposts.data?.events.some((e) => e.reposts > 0)}
              emptyMessage={`${SINCE_LAUNCH} — reposts accumulate as listings age. Check back soon.`}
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
