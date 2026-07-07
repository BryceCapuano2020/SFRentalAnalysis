// Per-listing negotiation intelligence. OUR analysis + metadata only — never any
// listing body text. Thin data renders honestly rather than faking confidence,
// and works for active AND delisted listings (we're the record once the
// Craigslist post dies).

import { useMemo } from 'react';
import { Link, useParams } from 'react-router-dom';
import type { EChartsOption } from 'echarts';
import { Chart } from '../components/Chart';
import { useListingDetail } from '../api/queries';
import { NotFound } from '../components/NotFound';
import type {
  CompStats,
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

// A repost group whose member prices spread > 15% is likely distinct units under
// one poster (e.g. ADU-1 vs ADU-2), not the same unit relisted — so the "same
// unit" framing would mislead. Needs 2+ priced members to judge.
export function repostPriceVaries(prices: (number | null | undefined)[]): boolean {
  const p = prices.filter((v): v is number => v != null && v > 0);
  if (p.length < 2) return false;
  return Math.max(...p) / Math.min(...p) - 1 > 0.15;
}

// Post-mortem tenure label. `||` (not `??`) so a 0-day lifecycle falls back to
// days_tracked; a still-0 result reads "< 1 day" rather than a bogus "0d".
export function postMortemDaysLabel(
  lifecycleDays: number | null,
  daysTracked: number,
): string {
  const days = lifecycleDays || daysTracked || 0;
  return days > 0 ? `${days}d` : '< 1 day';
}

// Chain members in stable chronological order: earliest first_seen first,
// cl_post_id breaks ties (deterministic regardless of server order).
export function sortChainMembers<T extends { first_seen: string; cl_post_id: number }>(
  members: T[],
): T[] {
  return [...members].sort(
    (a, b) => a.first_seen.localeCompare(b.first_seen) || a.cl_post_id - b.cl_post_id,
  );
}

export function ListingDetail() {
  const { id } = useParams<{ id: string }>();
  const numId = id ? Number(id) : undefined;
  const valid = numId != null && Number.isFinite(numId);
  const { data, isLoading, isError } = useListingDetail(valid ? numId : undefined);

  const notFound = (
    <NotFound
      title="Listing not found"
      message={
        <>
          {id ? (
            <>
              No tracked listing for <span className="mono">{id}</span>.
            </>
          ) : (
            'No listing id given.'
          )}{' '}
          It may have been rejected as spam at ingest, or never existed. Only clean,
          tracked listings have an intelligence page.
        </>
      }
      backTo="/listings"
      backLabel="← All listings"
    />
  );

  if (!valid) return notFound;
  if (isLoading) return <div className="state">Loading…</div>;
  if (isError || !data) return notFound;

  return (
    <div className="ld">
      <Header d={data} />
      {data.post_mortem && data.lifecycle.status === 'delisted' && (
        <PostMortemBanner pm={data.post_mortem} d={data} />
      )}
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
      {/* Back to wherever the listing lives: delisted rows come from the Gone
          archive, active rows from the main browser. */}
      <Link to={delisted ? '/gone' : '/listings'} className="ld-back">
        {delisted ? '← Gone' : '← All listings'}
      </Link>
      <div className="eyebrow">
        <span className={`ld-status ${delisted ? 'off' : 'on'}`}>
          {delisted ? 'Delisted' : 'Active'}
        </span>
        {' · CL '}
        <span className="mono">{l.cl_post_id}</span>
      </div>
      <h1 className="ld-title">{l.title}</h1>
      {/* Legal/attribution (REVIEW.md #18): the title above is quoted verbatim
          from the poster, not our copy — flag its source right under it. */}
      <a className="ld-cllink" href={l.url} target="_blank" rel="noreferrer">
        Title from the original Craigslist post ↗
      </a>
      {delisted && (
        <div className="ld-clnote">
          Delisted Craigslist links are dead — this page is the surviving record.
        </div>
      )}
      {/* Sans (not mono): IBM Plex Mono's comma garbles at display size — align
          digits with tabular-nums instead (see .ld-price). */}
      <div className="ld-price">{fmtUsd(l.price)}</div>
      <div className="ld-specs">{specs.join(' · ')}</div>
    </header>
  );
}

function PostMortemBanner({ pm, d }: { pm: PostMortem; d: Detail }) {
  const daysLabel = postMortemDaysLabel(d.lifecycle.days_on_market, pm.days_tracked);
  const cut =
    pm.total_cut_pct != null && pm.total_cut_pct < 0 ? (
      <>
        cut {fmtSignedPct(pm.total_cut_pct)} from initial{' '}
        <span className="ld-num">{fmtUsd(pm.initial_price)}</span>
      </>
    ) : (
      'no recorded cuts'
    );
  // Prices use .ld-num (sans + tabular-nums), not mono — same comma fix as .ld-price.
  return (
    <div className="ld-postmortem">
      <span className="eyebrow">Post-mortem</span>
      <div className="ld-pm-line">
        Delisted after <span className="ld-num">{daysLabel}</span> — final ask{' '}
        <span className="ld-num">{fmtUsd(pm.final_price)}</span>, {cut}.
      </div>
    </div>
  );
}

// --- price timeline --------------------------------------------------------

function Timeline({ points, days }: { points: PricePoint[]; days: number | null }) {
  const single = points.length <= 1;
  // Chart.tsx uses notMerge — memoize above the conditional so it isn't
  // rebuilt on unrelated parent re-renders when `single` is false.
  const option = useMemo(() => timelineOption(points), [points]);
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
        <Chart
          option={option}
          height={240}
          ariaLabel="Listing price history over time"
        />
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
      // minInterval floors tick spacing at one day — without it, a timeline
      // spanning just a few days (a common early price cut) gets sub-day
      // ticks that all format to the same {MM}-{dd} label, showing visible
      // repeats. hideOverlap still drops colliding ticks at narrow widths.
      minInterval: 24 * 3600 * 1000,
      axisLabel: { formatter: '{MM}-{dd}', hideOverlap: true },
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
  const hasBand = comps.median != null && comps.p25 != null && comps.p75 != null && price != null;
  // V1 comp fallback ladder: the hood x beds bucket was too thin, but the
  // citywide-by-beds tier (comps.is_citywide) had enough comps for a median —
  // no p25/p75 at that scope, so show a labeled vs-median read instead of the
  // full IQR band. Only the true "not enough comps at all" state (median null)
  // falls through to the dim caveat below.
  const citywideOnly = !hasBand && comps.is_citywide && comps.median != null && price != null;

  return (
    <section className="ld-panel">
      <div className="eyebrow">Market position</div>
      {hasBand ? (
        <MarketBand comps={comps} price={price!} beds={d.listing.beds} />
      ) : citywideOnly ? (
        <CitywideReadout comps={comps} price={price!} beds={d.listing.beds} />
      ) : (
        <div className="ld-flat dim">
          n={comps.n} — too few comparable listings to place this price (need 4+).
        </div>
      )}
    </section>
  );
}

// Median-only read over the citywide-by-beds fallback tier: no IQR at that
// scope, so this is a plain "vs the wider market" line rather than the band —
// labeled SF-wide so it's never mistaken for a neighborhood read.
function CitywideReadout({
  comps,
  price,
  beds,
}: {
  comps: CompStats;
  price: number;
  beds: number | null;
}) {
  const median = comps.median!;
  const pct = (price - median) / median;
  const dir = pct < 0 ? 'below' : pct > 0 ? 'above' : 'at';
  return (
    <div className="ld-flat">
      <span className="mono">{fmtSignedPct(pct)}</span> {dir} the{' '}
      <span className="mono">{fmtUsd(median)}</span> median of {comps.n} SF-wide{' '}
      {bedsLabel(beds)} listings — no neighborhood read yet.
    </div>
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
  // Suppress the p75 label when the IQR anchors sit within ~15% of the domain —
  // otherwise "lo" and "hi" overlap into a garble (mirrors the MarketPulse guard).
  const showHi = pos(p75) - pos(p25) >= 15;
  const degenerate = p25 === p75;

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
        {showHi && (
          <div className="lt-end hi mono" style={{ right: `${100 - pos(p75)}%` }}>
            {fmtUsd(p75)}
          </div>
        )}
      </div>
      <div className="ld-band-caption">
        {pct != null ? (
          <>
            <span className="mono">p{pct}</span> of {comps.n} active {bedsLabel(beds)}{' '}
            comps — median <span className="mono">{fmtUsd(median)}</span>
            {degenerate ? (
              <>
                {' '}
                · all {comps.n} at <span className="mono">{fmtUsd(p25)}</span>
              </>
            ) : (
              <>
                , IQR{' '}
                <span className="mono">
                  {fmtUsd(p25)}–{fmtUsd(p75)}
                </span>
              </>
            )}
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

// Span cell: "first → last", or "first (< 1 day)" when the two dates collapse to
// the same day (a same-day repost), or "first → active" when still live.
export function chainSpan(m: RepostGroup['members'][number]): string {
  const start = fmtDate(m.first_seen);
  if (!m.delisted_at) return `${start} → active`;
  const end = fmtDate(m.delisted_at);
  return end === start ? `${start} (< 1 day)` : `${start} → ${end}`;
}

function RepostChain({ group }: { group: RepostGroup }) {
  const total = daysSince(group.group_first_seen);
  const members = sortChainMembers(group.members);
  const varies = repostPriceVaries(members.map((m) => m.price));
  return (
    <section className="ld-panel">
      <div className="ld-panel-head">
        <div>
          <div className="eyebrow">Repost chain</div>
          <div className="ld-panel-sub">
            {varies
              ? 'Related listings from one poster — price varies; may span multiple units.'
              : 'Same unit relisted — a persistence signal, not fresh supply.'}
          </div>
        </div>
        <div className="ld-chain-total mono">
          {group.total_listings} listings · {total}d
        </div>
      </div>
      {/* Fade wrapper surfaces horizontal scroll on narrow screens (see media query). */}
      <div className="ld-chain-fade">
        <div className="ld-chain-scroll">
          <table className="ld-chain">
            <thead>
              <tr>
                <th>Listing</th>
                <th className="num">Ask</th>
                <th>On market</th>
              </tr>
            </thead>
            <tbody>
              {members.map((m) => (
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
                  <td className="mono ld-chain-span">{chainSpan(m)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}

