// Per-listing negotiation intelligence. OUR analysis + metadata only — never any
// listing body text. House rules: no opaque scores (leverage is broken into five
// components with raw inputs + sample sizes), thin data renders honestly rather
// than faking confidence, and works for active AND delisted listings (we're the
// record once the Craigslist post dies).

import { Link, useParams } from 'react-router-dom';
import type { EChartsOption } from 'echarts';
import { Chart } from '../components/Chart';
import { useListingDetail } from '../api/queries';
import type {
  CompStats,
  Leverage,
  LeverageComponents,
  ListingDetail as Detail,
  PostMortem,
  PricePoint,
  RepostGroup,
} from '../api/types';
import {
  bedsLabel,
  daysSince,
  fmtDate,
  fmtInt,
  fmtSignedPct,
  fmtUsd,
} from '../utils/format';

const TIER_LABEL: Record<string, string> = {
  strong: 'Strong leverage',
  moderate: 'Moderate leverage',
  limited: 'Limited leverage',
};

export function ListingDetail() {
  const { id } = useParams<{ id: string }>();
  const numId = id ? Number(id) : undefined;
  const valid = numId != null && Number.isFinite(numId);
  const { data, isLoading, isError } = useListingDetail(valid ? numId : undefined);

  if (!valid) return <NotFound id={id} />;
  if (isLoading) return <div className="state">Loading…</div>;
  if (isError || !data) return <NotFound id={id} />;

  return (
    <div className="ld">
      <Header d={data} />
      {data.post_mortem && data.lifecycle.status === 'delisted' && (
        <PostMortemBanner pm={data.post_mortem} d={data} />
      )}
      <LeveragePanel leverage={data.leverage} d={data} />
      <div className="ld-grid">
        <Timeline points={data.price_timeline} days={data.lifecycle.days_on_market} />
        <MarketPosition comps={data.comps} d={data} />
      </div>
      {data.repost_group && <RepostChain group={data.repost_group} />}
    </div>
  );
}

// --- header ----------------------------------------------------------------

function Header({ d }: { d: Detail }) {
  const l = d.listing;
  const delisted = d.lifecycle.status === 'delisted';
  const specs = [
    l.neighborhood ?? 'Neighborhood n/a',
    bedsLabel(l.beds),
    l.baths != null ? `${l.baths} ba` : null,
    l.sqft != null ? `${fmtInt(l.sqft)} sqft` : null,
  ].filter(Boolean);

  return (
    <header className="ld-head">
      <Link to="/listings" className="ld-back">
        ← All listings
      </Link>
      <div className="eyebrow">
        <span className={`ld-status ${delisted ? 'off' : 'on'}`}>
          {delisted ? 'Delisted' : 'Active'}
        </span>
        {' · CL '}
        <span className="mono">{l.cl_post_id}</span>
      </div>
      <h1 className="ld-title">{l.title}</h1>
      <div className="ld-price mono">{fmtUsd(l.price)}</div>
      <div className="ld-specs">{specs.join(' · ')}</div>
      <a className="ld-cllink" href={l.url} target="_blank" rel="noreferrer">
        View original on Craigslist ↗
      </a>
      {delisted && (
        <div className="ld-clnote">
          Delisted Craigslist links are dead — this page is the surviving record.
        </div>
      )}
    </header>
  );
}

function PostMortemBanner({ pm, d }: { pm: PostMortem; d: Detail }) {
  const days = d.lifecycle.days_on_market ?? pm.days_tracked;
  const cut =
    pm.total_cut_pct != null && pm.total_cut_pct < 0
      ? `cut ${fmtSignedPct(pm.total_cut_pct)} from initial ${fmtUsd(pm.initial_price)}`
      : 'no recorded cuts';
  return (
    <div className="ld-postmortem">
      <span className="eyebrow">Post-mortem</span>
      <div className="ld-pm-line">
        Delisted after <span className="mono">{days}d</span> — final ask{' '}
        <span className="mono">{fmtUsd(pm.final_price)}</span>, {cut}.
      </div>
    </div>
  );
}

// --- leverage (centerpiece) ------------------------------------------------

interface Row {
  name: string;
  value: string;
  detail: string;
  muted?: boolean;
}

function leverageRows(c: LeverageComponents, hood: string | null, beds: number | null): Row[] {
  const pp = c.price_position;
  const mt = c.market_time;
  const bucket = `${hood ?? 'citywide'} ${bedsLabel(beds)}`.trim();
  return [
    pp.percentile != null
      ? {
          name: 'Price position',
          value: `p${Math.round(pp.percentile * 100)}`,
          detail: `of ${pp.n} active ${bucket} comps priced at or below`,
        }
      : {
          name: 'Price position',
          value: '—',
          detail: `only ${pp.n} comps — accruing`,
          muted: true,
        },
    mt.ratio != null
      ? {
          name: 'Time on market',
          value: `${mt.ratio}×`,
          detail: `${mt.dom}d listed vs ${mt.norm_median}d bucket median, n=${mt.norm_n}${
            mt.scope === 'citywide' ? ' · citywide fallback' : ''
          }`,
        }
      : {
          name: 'Time on market',
          value: '—',
          detail: `${mt.dom}d listed · no bucket norm yet`,
          muted: true,
        },
    {
      name: 'Price cuts',
      value: String(c.cuts.count),
      detail:
        c.cuts.cumulative_pct < 0
          ? `${fmtSignedPct(c.cuts.cumulative_pct)} cumulative off initial`
          : 'no cuts observed',
      muted: c.cuts.count === 0,
    },
    {
      name: 'Repost persistence',
      value: String(c.repost_persistence.group_size),
      detail:
        c.repost_persistence.group_size > 1
          ? `relisted · ${c.repost_persistence.group_days ?? '?'}d total group market time`
          : 'single listing — no relist history',
      muted: c.repost_persistence.group_size <= 1,
    },
    {
      name: 'Competition',
      value: String(c.competition.active_comps),
      detail:
        c.competition.active_comps > 0
          ? 'active comparable listings competing'
          : 'no active comps — thin bucket',
      muted: c.competition.active_comps === 0,
    },
  ];
}

function LeveragePanel({ leverage, d }: { leverage: Leverage; d: Detail }) {
  const rows = leverageRows(leverage.components, d.listing.neighborhood, d.listing.beds);
  const tier = leverage.tier;
  const missing = rows.filter((r) => r.muted && r.name !== 'Price cuts').map((r) => r.name);

  return (
    <section className="ld-panel ld-leverage">
      <div className="ld-panel-head">
        <div>
          <div className="eyebrow">Negotiation leverage</div>
          <div className="ld-panel-sub">
            Components, not a black-box score — read each with its sample size.
          </div>
        </div>
        <span className={`ld-tier tier-${tier ?? 'null'}`}>
          {tier ? TIER_LABEL[tier] : 'Insufficient data'}
        </span>
      </div>

      {tier == null && (
        <div className="ld-insufficient">
          Not enough signal to rank yet
          {missing.length > 0 && ` — waiting on: ${missing.join(', ').toLowerCase()}`}.
        </div>
      )}

      <table className="ld-components">
        <tbody>
          {rows.map((r) => (
            <tr key={r.name} className={r.muted ? 'muted' : ''}>
              <td className="ld-comp-name">{r.name}</td>
              <td className="ld-comp-val mono">{r.value}</td>
              <td className="ld-comp-detail">{r.detail}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <Link to="/methodology" className="ld-method">
        How this is computed →
      </Link>
    </section>
  );
}

// --- price timeline --------------------------------------------------------

function Timeline({ points, days }: { points: PricePoint[]; days: number | null }) {
  const single = points.length <= 1;
  return (
    <section className="ld-panel">
      <div className="eyebrow">Price timeline</div>
      {single ? (
        <div className="ld-flat">
          No price changes observed
          {days != null ? ` over ${days}d tracked` : ''}
          {points[0] ? ` — ${fmtUsd(points[0].price)} throughout.` : '.'}
        </div>
      ) : (
        <Chart option={timelineOption(points)} height={240} />
      )}
    </section>
  );
}

function timelineOption(points: PricePoint[]): EChartsOption {
  return {
    grid: { left: 8, right: 16, top: 20, bottom: 24, containLabel: true },
    tooltip: {
      trigger: 'axis',
      confine: true,
      valueFormatter: (v) => fmtUsd(v as number),
    },
    xAxis: {
      type: 'time',
      axisLabel: { formatter: '{MM}-{dd}' },
    },
    yAxis: {
      type: 'value',
      scale: true,
      axisLabel: { formatter: (v: number) => fmtUsd(v) },
    },
    series: [
      {
        type: 'line',
        showSymbol: true, // sparse series — mark every observation
        symbolSize: 6,
        step: 'end', // asking price holds until the next observation
        lineStyle: { width: 2 },
        data: points.map((p) => [p.observed_at, p.price]),
      },
    ],
  };
}

// --- market position (rent-ladder language) --------------------------------

function MarketPosition({ comps, d }: { comps: CompStats; d: Detail }) {
  const price = d.listing.price;
  const ok = comps.median != null && comps.p25 != null && comps.p75 != null && price != null;

  return (
    <section className="ld-panel">
      <div className="eyebrow">Market position</div>
      {ok ? (
        <MarketBand comps={comps} price={price!} beds={d.listing.beds} />
      ) : (
        <div className="ld-flat dim">
          n={comps.n} — too few comparable listings to place this price (need 4+).
        </div>
      )}
    </section>
  );
}

function MarketBand({
  comps,
  price,
  beds,
}: {
  comps: CompStats;
  price: number;
  beds: number | null;
}) {
  const p25 = comps.p25!;
  const p75 = comps.p75!;
  const median = comps.median!;
  const lo = Math.min(p25, price);
  const hi = Math.max(p75, price);
  const pad = Math.max((hi - lo) * 0.18, 1);
  const dom = [lo - pad, hi + pad];
  const pos = (v: number) => ((v - dom[0]) / (dom[1] - dom[0])) * 100;
  const pct = comps.percentile != null ? Math.round(comps.percentile * 100) : null;

  return (
    <div className="ld-band">
      <div className="ld-band-track">
        <div
          className="lt-iqr"
          style={{ left: `${pos(p25)}%`, right: `${100 - pos(p75)}%` }}
        />
        <div className="lt-tick median" style={{ left: `${pos(median)}%` }} />
        <div className="ld-band-mark" style={{ left: `${pos(price)}%` }} />
        <div className="ld-band-price mono" style={{ left: `${pos(price)}%` }}>
          {fmtUsd(price)}
        </div>
        <div className="lt-end lo mono" style={{ left: `${pos(p25)}%` }}>
          {fmtUsd(p25)}
        </div>
        <div className="lt-end hi mono" style={{ right: `${100 - pos(p75)}%` }}>
          {fmtUsd(p75)}
        </div>
      </div>
      <div className="ld-band-caption">
        {pct != null ? (
          <>
            <span className="mono">p{pct}</span> of {comps.n} active {bedsLabel(beds)}{' '}
            comps — median <span className="mono">{fmtUsd(median)}</span>, IQR{' '}
            <span className="mono">
              {fmtUsd(p25)}–{fmtUsd(p75)}
            </span>
          </>
        ) : (
          <>
            {comps.n} comps · median <span className="mono">{fmtUsd(median)}</span>
          </>
        )}
      </div>
    </div>
  );
}

// --- repost chain ----------------------------------------------------------

function RepostChain({ group }: { group: RepostGroup }) {
  const total = daysSince(group.group_first_seen);
  return (
    <section className="ld-panel">
      <div className="ld-panel-head">
        <div>
          <div className="eyebrow">Repost chain</div>
          <div className="ld-panel-sub">
            Same unit relisted — a persistence signal, not fresh supply.
          </div>
        </div>
        <div className="ld-chain-total mono">
          {group.total_listings} listings · {total}d
        </div>
      </div>
      <table className="ld-chain">
        <thead>
          <tr>
            <th>Listing</th>
            <th className="num">Ask</th>
            <th>On market</th>
          </tr>
        </thead>
        <tbody>
          {group.members.map((m) => (
            <tr key={m.cl_post_id} className={m.is_self ? 'self' : ''}>
              <td>
                {m.is_self ? (
                  <span className="ld-chain-title">
                    {m.title} <span className="ld-self-tag">this listing</span>
                  </span>
                ) : (
                  <Link className="link-title" to={`/listing/${m.cl_post_id}`}>
                    {m.title}
                  </Link>
                )}
              </td>
              <td className="num mono">{fmtUsd(m.price)}</td>
              <td className="mono ld-chain-span">
                {fmtDate(m.first_seen)} → {m.delisted_at ? fmtDate(m.delisted_at) : 'active'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

// --- not found -------------------------------------------------------------

function NotFound({ id }: { id?: string }) {
  return (
    <div className="ld">
      <Link to="/listings" className="ld-back">
        ← All listings
      </Link>
      <div className="ld-notfound">
        <h1 className="page-title">Listing not found</h1>
        <p className="page-desc">
          {id ? (
            <>
              No tracked listing for <span className="mono">{id}</span>.
            </>
          ) : (
            'No listing id given.'
          )}{' '}
          It may have been rejected as spam at ingest, or never existed. Only clean,
          tracked listings have an intelligence page.
        </p>
      </div>
    </div>
  );
}
