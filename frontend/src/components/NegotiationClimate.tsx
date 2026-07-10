// Negotiation Climate — market movement. How fast listings clear (time-to-
// delist), by beds and by neighborhood. Metrics are honestly sparse on a
// young tracker: thin buckets dim and are called out rather than dropped.

import { useMemo } from 'react';
import type { EChartsOption } from 'echarts';
import { Chart } from './Chart';
import { InfoTip } from './InfoTip';
import { AsyncState, Card } from './ui';
import { useNegotiation } from '../api/queries';
import { useFilters } from '../state/filters';
import { DOM_CAVEAT, DOM_CAVEAT_SHORT, SINCE_LAUNCH } from '../utils/copy';
import type { NegotiationBedsBucket, NegotiationHoodBucket } from '../api/types';
import { bedsLabel } from '../utils/format';

// Buckets thinner than this read as noise → dimmed / excluded with a note.
const MIN_N = 5;

export function NegotiationClimate() {
  const { filters } = useFilters();
  const neg = useNegotiation({
    hood: filters.hood,
    beds_min: filters.bedsMin,
    beds_max: filters.bedsMax,
  });
  const d = neg.data;

  return (
    <section className="pulse neg">
      <div className="pulse-head">
        <div className="eyebrow">Negotiation Climate</div>
        <h2 className="pulse-title">Market movement</h2>
        <p className="pulse-desc">
          How fast listings leave the market.
        </p>
      </div>

      <div className="grid">
        <Card
          title="Time to delist · by beds"
          sub={
            <>
              median days before delisting · bar length √-scaled
              <InfoTip label="Why might this run low?" to="/methodology">
                {DOM_CAVEAT}
              </InfoTip>
            </>
          }
          span={4}
        >
          <AsyncState
            isLoading={neg.isLoading}
            isError={neg.isError}
            isEmpty={!d?.time_to_delist.by_beds.length}
            emptyMessage={`${SINCE_LAUNCH} — time-to-delist fills in as listings leave the market. Check back soon.`}
            skeleton="chart"
            skeletonProps={{ height: 244 }}
          >
            {d && <DelistByBeds rows={d.time_to_delist.by_beds} />}
          </AsyncState>
        </Card>

        <Card
          title="Time to delist · by neighborhood"
          sub={
            <>
              top areas by sample · median days · bar length √-scaled
              <InfoTip label="Why might this run low?" to="/methodology">
                {DOM_CAVEAT_SHORT}
              </InfoTip>
            </>
          }
          span={8}
        >
          <AsyncState
            isLoading={neg.isLoading}
            isError={neg.isError}
            isEmpty={!d?.time_to_delist.by_hood.length}
            emptyMessage={`${SINCE_LAUNCH} — time-to-delist fills in as listings leave the market. Check back soon.`}
            skeleton="chart"
            skeletonProps={{ height: 340 }}
          >
            {d && <DelistByHood rows={d.time_to_delist.by_hood} />}
          </AsyncState>
        </Card>
      </div>
    </section>
  );
}

// Median time-to-delist by beds — bars, n surfaced in the tooltip; thin buckets
// render in hairline grey rather than pine.
function DelistByBeds({ rows }: { rows: NegotiationBedsBucket[] }) {
  // Chart.tsx uses notMerge — memoize on rows so parent re-renders don't
  // force a needless ECharts teardown/rebuild.
  const option = useMemo<EChartsOption>(
    () => ({
      grid: { left: 8, right: 16, top: 18, bottom: 26, containLabel: true },
      tooltip: {
        trigger: 'axis',
        formatter: (p: unknown) => {
          const i = (p as { dataIndex: number }[])[0].dataIndex;
          const r = rows[i];
          return `${bedsLabel(r.beds)}<br/>median ${r.median_days}d · n=${r.n}`;
        },
      },
      xAxis: { type: 'category', data: rows.map((r) => bedsLabel(r.beds)) },
      // √-scaled height so data-rich short buckets stay readable next to outliers;
      // axis labels are hidden (transformed units) — real days ride the bar labels.
      yAxis: { type: 'value', show: false },
      series: [
        {
          type: 'bar',
          barMaxWidth: 42,
          label: {
            show: true,
            position: 'top',
            formatter: (p) => `${rows[(p as { dataIndex: number }).dataIndex].median_days}d`,
          },
          data: rows.map((r) => ({
            value: Math.sqrt(r.median_days),
            itemStyle: { color: r.n < MIN_N ? '#c9cdc7' : '#17604a' },
          })),
        },
      ],
    }),
    [rows],
  );
  return (
    <>
      <Chart
        option={option}
        height={244}
        ariaLabel="Median time to delist by bedroom count"
      />
      <p className="neg-caveat">
        Delisting ≠ confirmed rented; medians reflect the days of tracking so far.
        Grey bars are thin samples (n&nbsp;&lt;&nbsp;{MIN_N}).
      </p>
    </>
  );
}

// Top ~12 neighborhoods by sample, horizontal bars. Sub-threshold buckets dim
// and are called out below rather than dropped silently.
function DelistByHood({ rows }: { rows: NegotiationHoodBucket[] }) {
  const top = [...rows].sort((a, b) => b.n - a.n).slice(0, 12);
  // √-scaled widths keep short data-rich buckets visible next to outliers; the
  // real median rides the meta label so truth stays in the numbers.
  const maxRoot = Math.sqrt(Math.max(...top.map((r) => r.median_days), 1));
  const thin = top.filter((r) => r.n < MIN_N).length;
  return (
    <div className="neg-bars">
      {top.map((r) => (
        <div
          key={r.neighborhood_id}
          className={`neg-row${r.n < MIN_N ? ' thin' : ''}`}
        >
          <div className="neg-name" title={r.name}>
            {r.name}
          </div>
          <div className="neg-track">
            <div
              className="neg-fill"
              style={{ width: `${(Math.sqrt(r.median_days) / maxRoot) * 100}%` }}
            />
          </div>
          <div className="neg-meta mono">
            {r.median_days}d · n{r.n}
          </div>
        </div>
      ))}
      {thin > 0 && (
        <p className="neg-caveat">
          {thin} area{thin > 1 ? 's' : ''} dimmed for thin samples
          (n&nbsp;&lt;&nbsp;{MIN_N}).
        </p>
      )}
    </div>
  );
}
