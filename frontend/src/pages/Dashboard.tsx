// Dashboard: global filters drive trend, comparison, velocity, distribution,
// inventory and scam-rate views (DESIGN.md §9).

import { Chart } from '../components/Chart';
import { FilterBar } from '../components/FilterBar';
import { MarketPulse } from '../components/MarketPulse';
import { NeighborhoodTable } from '../components/NeighborhoodTable';
import { AsyncState, Card, Stat } from '../components/ui';
import {
  distributionOption,
  inventoryOption,
  priceCutsOption,
  scamRateOption,
  trendOption,
  velocityOption,
} from '../components/charts/options';
import {
  useDistribution,
  useInventory,
  useLastRun,
  useNeighborhoodStats,
  usePriceCuts,
  useScamRate,
  useTrends,
  useVelocity,
} from '../api/queries';
import { useFilters } from '../state/filters';
import { fmtInt, fmtPct, fmtUsd } from '../utils/format';
import { bedsLabel } from '../utils/format';

export function Dashboard() {
  const { filters } = useFilters();
  const statFilter = {
    hood: filters.hood,
    beds: filters.beds,
    window: filters.window,
  };

  const trends = useTrends(statFilter);
  const stats = useNeighborhoodStats();
  const velocity = useVelocity({ hood: filters.hood, beds: filters.beds });
  const distribution = useDistribution(statFilter);
  const inventory = useInventory(filters.hood);
  const scam = useScamRate(filters.window);
  const priceCuts = usePriceCuts(filters.window);
  const lastRun = useLastRun();

  const scamPct = scam.data ? fmtPct(scam.data.overall_rate) : '—';
  const totalInventory =
    inventory.data?.counts.reduce((s, c) => s + c.count, 0) ?? null;
  const medianDom = velocity.data?.median_dom ?? null;
  // headline median for current filter = latest median across series.
  const latestMedian = trends.data?.series.length
    ? Math.round(
        trends.data.series.reduce((s, ser) => {
          const pts = ser.points;
          return s + (pts.length ? pts[pts.length - 1].median : 0);
        }, 0) / trends.data.series.length,
      )
    : null;

  return (
    <div>
      <h1 className="page-title">Market Overview</h1>
      <p className="page-desc">
        San Francisco rentals from Craigslist ·{' '}
        {filters.hood ? 'selected neighborhood' : 'all neighborhoods'} ·{' '}
        {filters.beds !== undefined ? bedsLabel(filters.beds) : 'all beds'} ·{' '}
        {filters.window}
      </p>

      <FilterBar />

      <div className="metrics-strip">
        <Stat
          label="Median rent"
          value={fmtUsd(latestMedian)}
          sub="latest, current filter"
        />
        <Stat
          label="Active inventory"
          value={fmtInt(totalInventory)}
          sub="listings on market"
        />
        <Stat
          label="Median days on market"
          value={medianDom == null ? '—' : `${medianDom}d`}
          sub="time to delist"
        />
        <Stat
          label="Scam rejection rate"
          value={scamPct}
          sub={
            lastRun.data
              ? `${lastRun.data.rejected_rule + lastRun.data.rejected_llm} rejected last run`
              : 'gated at ingest'
          }
        />
      </div>

      <div className="grid">
        <Card
          title="Rent trend"
          sub="median with p25–p75 band"
          span={8}
        >
          <AsyncState
            isLoading={trends.isLoading}
            isError={trends.isError}
            isEmpty={!trends.data?.series.length}
          >
            {trends.data && (
              <Chart option={trendOption(trends.data)} height={300} />
            )}
          </AsyncState>
        </Card>

        <Card title="Inventory by beds" sub="active listings" span={4}>
          <AsyncState
            isLoading={inventory.isLoading}
            isError={inventory.isError}
            isEmpty={!inventory.data?.counts.length}
          >
            {inventory.data && (
              <Chart option={inventoryOption(inventory.data)} height={300} />
            )}
          </AsyncState>
        </Card>

        <Card
          title="Neighborhood comparison"
          sub="click a column to sort"
          span={8}
          flush
        >
          <AsyncState isLoading={stats.isLoading} isError={stats.isError}>
            {stats.data && <NeighborhoodTable rows={stats.data} />}
          </AsyncState>
        </Card>

        <Card
          title="Rent distribution"
          sub="current filter"
          span={4}
        >
          <AsyncState
            isLoading={distribution.isLoading}
            isError={distribution.isError}
            isEmpty={!distribution.data?.buckets.length}
          >
            {distribution.data && (
              <Chart
                option={distributionOption(distribution.data)}
                height={300}
              />
            )}
          </AsyncState>
        </Card>
      </div>

      <MarketPulse />

      <div className="grid">
        <Card
          title="Market velocity"
          sub={medianDom == null ? '' : `median ${medianDom}d on market`}
          span={6}
        >
          <AsyncState
            isLoading={velocity.isLoading}
            isError={velocity.isError}
            isEmpty={!velocity.data?.distribution.some((d) => d.count > 0)}
          >
            {velocity.data && (
              <Chart option={velocityOption(velocity.data)} height={260} />
            )}
          </AsyncState>
        </Card>

        <Card
          title="Scam-rate trend"
          sub={scam.data ? `avg ${scamPct}` : ''}
          span={6}
        >
          <AsyncState isLoading={scam.isLoading} isError={scam.isError}>
            {scam.data && (
              <Chart option={scamRateOption(scam.data)} height={260} />
            )}
          </AsyncState>
        </Card>

        <Card
          title="Price cuts & reposts"
          sub={
            priceCuts.data?.avg_cut_pct != null
              ? `avg cut ${priceCuts.data.avg_cut_pct}%`
              : 'motivated landlords'
          }
          span={12}
        >
          <AsyncState
            isLoading={priceCuts.isLoading}
            isError={priceCuts.isError}
            isEmpty={
              !priceCuts.data?.events.some(
                (e) => e.price_cuts > 0 || e.reposts > 0,
              )
            }
          >
            {priceCuts.data && (
              <Chart option={priceCutsOption(priceCuts.data)} height={260} />
            )}
          </AsyncState>
        </Card>
      </div>
    </div>
  );
}
