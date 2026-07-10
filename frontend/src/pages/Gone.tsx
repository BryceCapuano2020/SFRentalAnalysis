// Gone — recently-delisted archive feed. For data-nerd renters, delisted
// listings are the closest public signal to "what actually rents": the asking
// price at the moment a unit disappeared. Honest caveat: delisting is not a
// confirmed rental — some listings expire or get pulled. Filter state (hood /
// beds / page) lives in the URL so reloads and deep links restore the view.

import { useEffect, useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useDelistedListings, useNeighborhoods } from '../api/queries';
import { AsyncState } from '../components/ui';
import { BedroomRangeFilter } from '../components/BedroomRangeFilter';
import {
  parseBedsRange,
  serializeBedsRange,
  type BedsRange,
} from '../state/filters';
import {
  bedsLabel,
  fmtDate,
  fmtInt,
  fmtSignedPct,
  fmtUsd,
} from '../utils/format';
import type { DelistedListing } from '../api/types';

const PAGE_SIZE = 25;
// Stable reference so `rows` doesn't change identity across renders while
// loading, which would otherwise re-trigger the useMemos below on every render.
const EMPTY_ROWS: DelistedListing[] = [];

// Median of a numeric column (nulls dropped); null when the column is empty.
function median(vals: (number | null)[]): number | null {
  const xs = vals.filter((v): v is number => v != null).sort((a, b) => a - b);
  if (!xs.length) return null;
  const m = Math.floor(xs.length / 2);
  return xs.length % 2 ? xs[m] : Math.round((xs[m - 1] + xs[m]) / 2);
}

// The Δ column is dead weight until cuts accrue — every live row has a null
// lifetime cut, so it's all em-dashes yet still costs the width that pushes
// Final Ask off narrow screens. Drop it until a cut appears; it self-restores
// (mirrors NeighborhoodTable's WoW guard).
export const hasCuts = (rows: Pick<DelistedListing, 'total_cut_pct'>[]): boolean =>
  rows.some((r) => r.total_cut_pct != null);

// Rows delisted within their first scrape cycle report DOM 0 (never confirmed
// active) — same-cycle noise. Excluded from the median and shown as "< 1 cycle".
export const isSameCycle = (dom: number | null): boolean => dom === 0;

const numParam = (v: string | null): number | undefined =>
  v && /^\d+$/.test(v) ? Number(v) : undefined;

export function Gone() {
  const { data: hoods } = useNeighborhoods();
  const [params, setParams] = useSearchParams();

  const hoodRaw = numParam(params.get('hood'));
  const { bedsMin, bedsMax } = parseBedsRange(params);
  const page = Math.max(1, numParam(params.get('page')) ?? 1);

  // Same deep-link guard as Listings: a `hood` id absent from the loaded
  // neighborhoods list must not reach the API once the list is known, or the
  // select shows "All" while the query still filters to a dead id. Assume
  // valid while the list is still loading so a real hood isn't dropped early.
  const hood = useMemo(() => {
    if (hoodRaw == null) return undefined;
    if (!hoods) return hoodRaw;
    return hoods.some((h) => h.id === hoodRaw) ? hoodRaw : undefined;
  }, [hoodRaw, hoods]);

  // Merge a patch into the URL; any filter change resets to page 1. Filter
  // tweaks default to `replace` (no history spam while adjusting); pagination
  // passes `{ replace: false }` to push, so Back steps through pages one at a
  // time instead of exiting the archive.
  const update = (
    patch: Record<string, number | undefined>,
    opts?: { replace?: boolean },
  ) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        for (const [k, v] of Object.entries(patch)) {
          if (v === undefined) next.delete(k);
          else next.set(k, String(v));
        }
        if (!('page' in patch)) next.delete('page');
        return next;
      },
      { replace: opts?.replace ?? true },
    );
  };

  // Beds range → bmin/bmax URL keys, resetting to page 1 like any filter change.
  const updateBeds = (r: BedsRange) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        serializeBedsRange(r, next);
        next.delete('page');
        return next;
      },
      { replace: true },
    );

  const { data, isLoading, isError } = useDelistedListings({
    hood,
    beds_min: bedsMin,
    beds_max: bedsMax,
    status: 'delisted',
    page,
  });

  const rows = data?.data ?? EMPTY_ROWS;
  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  // Same out-of-range-page dead-end guard as Listings: a stale/hand-edited
  // `?page=` beyond the real total must clamp back to the last valid page
  // rather than show a contentless empty state under a nonzero total.
  useEffect(() => {
    if (data && page > totalPages) update({ page: totalPages });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, page, totalPages]);

  // Summary computed over the loaded page only — labeled "· this page" so the
  // scope is honest (no extra fetch to aggregate the full archive).
  const summary = useMemo(() => {
    if (!rows.length) return null;
    const withCut = rows.filter((r) => r.total_cut_pct != null && r.total_cut_pct < 0);
    return {
      medianAsk: median(rows.map((r) => r.final_price)),
      // Exclude same-cycle rows (DOM 0) — they'd drag the median toward zero
      // without reflecting any real time on market.
      medianDom: median(
        rows.map((r) => (isSameCycle(r.days_on_market) ? null : r.days_on_market)),
      ),
      cutShare: withCut.length / rows.length,
    };
  }, [rows]);

  const showDelta = useMemo(() => hasCuts(rows), [rows]);

  return (
    <div>
      <div className="eyebrow">Archive · Recently delisted</div>
      <h1 className="page-title">Gone — recently delisted</h1>
      <p className="page-desc">
        The closest public signal to what actually rents: asking prices the
        moment listings disappeared. Caveat — delisting isn’t a confirmed rental;
        some expire or get pulled.{' '}
        {/* Suppress the count when empty — "0 listings gone" reads as a broken
            archive rather than an empty filter result. Pluralize honestly. */}
        {data != null && data.total > 0 && (
          <>
            {fmtInt(data.total)} listing{data.total === 1 ? '' : 's'} gone.
          </>
        )}
      </p>

      <div className="filterbar">
        <div className="field">
          <label htmlFor="g-hood">Neighborhood</label>
          <select
            id="g-hood"
            value={hood ?? ''}
            onChange={(e) =>
              update({ hood: e.target.value ? Number(e.target.value) : undefined })
            }
          >
            <option value="">All</option>
            {hoods?.map((h) => (
              <option key={h.id} value={h.id}>
                {h.name}
              </option>
            ))}
          </select>
        </div>
        <BedroomRangeFilter
          idPrefix="g-beds"
          value={{ bedsMin, bedsMax }}
          onChange={updateBeds}
        />
      </div>

      {summary && (
        <div className="metrics-strip">
          <div className="metric">
            <div className="metric-label">Median final ask</div>
            <div className="metric-value">{fmtUsd(summary.medianAsk)}</div>
            <div className="metric-sub">· this page</div>
          </div>
          <div className="metric">
            <div className="metric-label">Median DOM</div>
            <div className="metric-value">
              {summary.medianDom == null ? '—' : `${summary.medianDom}d`}
            </div>
            <div className="metric-sub">excl. same-cycle · this page</div>
          </div>
          <div className="metric">
            <div className="metric-label">Share with a cut</div>
            <div className="metric-value">
              {(summary.cutShare * 100).toFixed(0)}%
            </div>
            <div className="metric-sub">· this page</div>
          </div>
        </div>
      )}

      <AsyncState
        isLoading={isLoading}
        isError={isError}
        isEmpty={data?.data.length === 0}
        emptyMessage="No delisted listings for this selection"
        skeleton="table"
        skeletonProps={{ rows: PAGE_SIZE }}
      >
        {data && (
          <>
            <div className="table-fade gone-fade">
              <div className="table-wrap">
                <table className="g-table">
                  <thead>
                    <tr>
                      <th scope="col">Delisted</th>
                      <th scope="col">Title</th>
                      <th scope="col" className="num">Final ask</th>
                      {showDelta && (
                        <th scope="col" className="num g-hide-sm">Δ from initial</th>
                      )}
                      <th scope="col" className="num">DOM</th>
                      <th scope="col" className="g-hide-sm">Hood</th>
                      <th scope="col" className="g-hide-sm">Beds</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((l: DelistedListing) => (
                      <tr key={l.cl_post_id}>
                        <td>{fmtDate(l.delisted_at)}</td>
                        <td>
                          <Link className="link-title" to={`/listing/${l.cl_post_id}`}>
                            Listing #{l.cl_post_id}
                          </Link>
                        </td>
                        <td className="num">{fmtUsd(l.final_price)}</td>
                        {showDelta && (
                          <td
                            className={`num g-hide-sm ${
                              (l.total_cut_pct ?? 0) < 0 ? 'delta-cut' : ''
                            }`}
                          >
                            {fmtSignedPct(l.total_cut_pct)}
                          </td>
                        )}
                        <td className="num">
                          {l.days_on_market == null ? (
                            '—'
                          ) : isSameCycle(l.days_on_market) ? (
                            <span className="dom-samecycle">&lt; 1 cycle</span>
                          ) : (
                            `${l.days_on_market}d`
                          )}
                        </td>
                        <td className="g-hide-sm">{l.neighborhood ?? '—'}</td>
                        <td className="g-hide-sm">{bedsLabel(l.beds)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="gone-cards">
              {rows.map((l: DelistedListing) => (
                <div key={l.cl_post_id} className="listing-card">
                  <Link className="lc-title link-title" to={`/listing/${l.cl_post_id}`}>
                    Listing #{l.cl_post_id}
                  </Link>
                  <div className="lc-price mono">{fmtUsd(l.final_price)}</div>
                  <div className="lc-meta">
                    {showDelta && l.total_cut_pct != null && (
                      <>
                        <span
                          className={
                            l.total_cut_pct < 0 ? 'delta-cut' : ''
                          }
                        >
                          {fmtSignedPct(l.total_cut_pct)}
                        </span>
                        {' · '}
                      </>
                    )}
                    {l.days_on_market == null ? (
                      '—'
                    ) : isSameCycle(l.days_on_market) ? (
                      <span className="dom-samecycle">&lt; 1 cycle</span>
                    ) : (
                      <span>{l.days_on_market}d</span>
                    )}
                    {l.neighborhood && (
                      <>
                        {' · '}
                        <span>{l.neighborhood}</span>
                      </>
                    )}
                    {' · '}
                    <span>{bedsLabel(l.beds)}</span>
                    {' · '}
                    <span className="lc-delisted">
                      gone {fmtDate(l.delisted_at)}
                    </span>
                  </div>
                </div>
              ))}
            </div>
            <div className="pagination">
              <button
                disabled={page <= 1}
                onClick={() => update({ page: page - 1 }, { replace: false })}
              >
                Prev
              </button>
              <span className="count">
                {page} / {totalPages}
              </span>
              <button
                disabled={page >= totalPages}
                onClick={() => update({ page: page + 1 }, { replace: false })}
              >
                Next
              </button>
              <span className="total">{fmtInt(data.total)} delisted</span>
            </div>
          </>
        )}
      </AsyncState>
    </div>
  );
}
