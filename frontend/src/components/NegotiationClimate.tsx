// Negotiation Climate — "where renters have leverage". The active leverage mix,
// how fast listings clear (time-to-delist), and a cut watch (first-cut timing,
// cut-depth histogram, biggest active cuts). Metrics are honestly sparse on a
// young tracker: buckets show n, thin ones dim, and the cut watch shows one
// honest empty state until cuts accrue — panels light up automatically.

import { Link } from 'react-router-dom';
import type { EChartsOption } from 'echarts';
import { Chart } from './Chart';
import { InfoTip } from './InfoTip';
import { AsyncState, Card } from './ui';
import { useNegotiation } from '../api/queries';
import { useFilters } from '../state/filters';
import type {
  NegotiationActiveCut,
  NegotiationBedsBucket,
  NegotiationCutBin,
  NegotiationHoodBucket,
  NegotiationLeverageMix,
} from '../api/types';
import { bedsLabel, fmtInt, fmtPct, fmtUsd } from '../utils/format';

// Buckets thinner than this read as noise → dimmed / excluded with a note.
const MIN_N = 5;

const LEVERAGE = [
  { key: 'strong', label: 'Strong', cls: 'strong' },
  { key: 'moderate', label: 'Moderate', cls: 'moderate' },
  { key: 'limited', label: 'Limited', cls: 'limited' },
  { key: 'insufficient', label: 'Insufficient', cls: 'insufficient' },
] as const;

const sum = (m: NegotiationLeverageMix): number =>
  m.strong + m.moderate + m.limited + m.insufficient;

// U+2212 minus signed percent from a signed fraction: "−12%".
const fmtCut = (v: number): string => `−${Math.abs(Math.round(v * 100))}%`;

const binLabel = (b: NegotiationCutBin): string =>
  b.max >= 1 ? `${Math.round(b.min * 100)}%+` : `${Math.round(b.min * 100)}–${Math.round(b.max * 100)}%`;

export function NegotiationClimate() {
  const { filters } = useFilters();
  const neg = useNegotiation({ hood: filters.hood, beds: filters.beds });
  const d = neg.data;
  const mix = d?.leverage_mix;
  const total = mix ? sum(mix) : 0;

  return (
    <section className="pulse neg">
      <div className="pulse-head">
        <div className="eyebrow">Negotiation Climate</div>
        <h2 className="pulse-title">
          Where renters have leverage
          <InfoTip label="What's leverage?" to="/methodology#leverage">
            A tier — strong, moderate, or limited — scored from time-on-market,
            price cuts, and reposts, not a black-box guess.
          </InfoTip>
        </h2>
      </div>

      {mix && total > 0 && <NegTiles neg={d!} total={total} />}

      <div className="grid">
        <Card
          title="Leverage mix"
          sub="active listings · negotiating position"
          span={12}
        >
          <AsyncState
            isLoading={neg.isLoading}
            isError={neg.isError}
            isEmpty={total === 0}
            skeleton="chart"
          >
            {mix && <LeverageBar mix={mix} total={total} />}
          </AsyncState>
        </Card>

        <Card
          title="Time to delist · by beds"
          sub="median days before delisting · bar length √-scaled"
          span={4}
        >
          <AsyncState
            isLoading={neg.isLoading}
            isError={neg.isError}
            isEmpty={!d?.time_to_delist.by_beds.length}
            skeleton="chart"
            skeletonProps={{ height: 244 }}
          >
            {d && <DelistByBeds rows={d.time_to_delist.by_beds} />}
          </AsyncState>
        </Card>

        <Card
          title="Time to delist · by neighborhood"
          sub="top areas by sample · median days · bar length √-scaled"
          span={8}
        >
          <AsyncState
            isLoading={neg.isLoading}
            isError={neg.isError}
            isEmpty={!d?.time_to_delist.by_hood.length}
            skeleton="chart"
          >
            {d && <DelistByHood rows={d.time_to_delist.by_hood} />}
          </AsyncState>
        </Card>

        <Card
          title="Cut watch"
          sub="first-cut timing · depth · biggest active cuts"
          span={12}
        >
          <AsyncState
            isLoading={neg.isLoading}
            isError={neg.isError}
            skeleton="table"
            // biggest_active_cuts is capped at 10 server-side.
            skeletonProps={{ rows: 10 }}
          >
            {d && (
              <CutWatch
                firstCut={d.days_to_first_cut}
                depth={d.cut_depth}
                cuts={d.biggest_active_cuts}
              />
            )}
          </AsyncState>
        </Card>
      </div>
    </section>
  );
}

// Open metric tiles (strip language, not boxed). Share of actives with real
// leverage is the headline; the rest lean on the still-accruing cut data.
function NegTiles({
  neg,
  total,
}: {
  neg: NonNullable<ReturnType<typeof useNegotiation>['data']>;
  total: number;
}) {
  const { strong, moderate } = neg.leverage_mix;
  const cutsTracked = neg.cut_depth.reduce((s, b) => s + b.count, 0);
  const first = neg.days_to_first_cut;
  return (
    <div className="pulse-strip">
      <Tile
        label="Renter leverage"
        value={fmtPct((strong + moderate) / total, 0)}
        sub="strong + moderate share"
      />
      <Tile label="Strong signals" value={fmtInt(strong)} sub="high-confidence" />
      <Tile
        label="First price cut"
        value={first.median_days != null ? `${first.median_days}d` : '—'}
        sub={first.n ? `median · ${fmtInt(first.n)} cuts` : 'no cuts yet'}
      />
      <Tile
        label="Active cuts"
        value={fmtInt(cutsTracked)}
        sub="listings with a cut"
      />
    </div>
  );
}

function Tile({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="pulse-tile">
      <div className="metric-label">{label}</div>
      <div className="metric-value mono">{value}</div>
      <div className="metric-sub">{sub}</div>
    </div>
  );
}

// Single horizontal stacked bar across strong/moderate/limited/insufficient,
// counts + % in the legend. Segments narrower than ~9% drop their inline label.
function LeverageBar({
  mix,
  total,
}: {
  mix: NegotiationLeverageMix;
  total: number;
}) {
  return (
    <div className="lev">
      <div className="lev-bar">
        {LEVERAGE.map(({ key, label, cls }) => {
          const count = mix[key];
          if (!count) return null;
          const pct = (count / total) * 100;
          return (
            <div
              key={key}
              className={`lev-seg ${cls}`}
              style={{ width: `${pct}%` }}
              title={`${label} · ${count} (${pct.toFixed(0)}%)`}
            >
              {pct >= 9 && <span className="mono">{pct.toFixed(0)}%</span>}
            </div>
          );
        })}
      </div>
      <div className="lev-legend">
        {LEVERAGE.map(({ key, label, cls }) => (
          <span key={key} className="lev-key">
            <i className={`lev-dot ${cls}`} />
            {label}
            <span className="mono lev-count">
              {fmtInt(mix[key])} · {((mix[key] / total) * 100).toFixed(0)}%
            </span>
          </span>
        ))}
      </div>
      <div className="lev-note">
        Leverage blends time-on-market and price movement across{' '}
        <span className="mono">{fmtInt(total)}</span> active listings.{' '}
        <Link to="/methodology">How this is scored</Link>
      </div>
    </div>
  );
}

// Median time-to-delist by beds — bars, n surfaced in the tooltip; thin buckets
// render in hairline grey rather than pine.
function DelistByBeds({ rows }: { rows: NegotiationBedsBucket[] }) {
  const option: EChartsOption = {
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
  };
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

// Cut watch — one honest combined empty state until any cut lands, then the
// first-cut stat, depth histogram, and active-cut leaderboard fill in.
function CutWatch({
  firstCut,
  depth,
  cuts,
}: {
  firstCut: { median_days: number | null; n: number };
  depth: NegotiationCutBin[];
  cuts: NegotiationActiveCut[];
}) {
  const depthTotal = depth.reduce((s, b) => s + b.count, 0);
  const isEmpty =
    firstCut.median_days == null && depthTotal === 0 && cuts.length === 0;

  if (isEmpty) {
    return (
      <div className="state cut-empty">
        No price cuts observed yet — the tracker records every cut from here on.
      </div>
    );
  }

  const option: EChartsOption = {
    grid: { left: 8, right: 16, top: 16, bottom: 26, containLabel: true },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: depth.map(binLabel) },
    yAxis: { type: 'value', name: 'listings', nameGap: 22 },
    series: [
      { type: 'bar', barMaxWidth: 44, itemStyle: { color: '#b3541e' }, data: depth.map((b) => b.count) },
    ],
  };

  return (
    <div className="cut-watch">
      <div className="cut-lead">
        <div className="metric">
          <div className="metric-label">First cut</div>
          <div className="metric-value mono">
            {firstCut.median_days != null ? `${firstCut.median_days}d` : '—'}
          </div>
          <div className="metric-sub">
            {firstCut.n ? `median · ${fmtInt(firstCut.n)} cuts` : 'no timing yet'}
          </div>
        </div>
        <div className="cut-depth">
          <div className="card-sub">Cut depth · magnitude off initial ask</div>
          <Chart
            option={option}
            height={180}
            ariaLabel="Price cut depth distribution"
          />
        </div>
      </div>

      {cuts.length > 0 && <CutLeaderboard cuts={cuts} />}
    </div>
  );
}

function CutLeaderboard({ cuts }: { cuts: NegotiationActiveCut[] }) {
  return (
    <div className="table-scroll cut-table">
      <table>
        <thead>
          <tr>
            <th>Listing</th>
            <th>Neighborhood</th>
            <th className="num">Now</th>
            <th className="num">Was</th>
            <th className="num">Cut</th>
            <th className="num">DOM</th>
          </tr>
        </thead>
        <tbody>
          {cuts.map((c) => (
            <tr key={c.cl_post_id}>
              <td>
                <Link
                  className="link-title"
                  to={`/listing/${c.cl_post_id}`}
                  title={c.title}
                >
                  {c.title}
                </Link>
              </td>
              <td>{c.neighborhood ?? '—'}</td>
              <td className="num">{fmtUsd(c.price)}</td>
              <td className="num">{fmtUsd(c.initial_price)}</td>
              <td className="num cut-neg">{fmtCut(c.cut_pct)}</td>
              <td className="num">{c.days_on_market}d</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
