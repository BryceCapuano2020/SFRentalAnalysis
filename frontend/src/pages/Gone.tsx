// Gone — recently-delisted archive feed. For data-nerd renters, delisted
// listings are the closest public signal to "what actually rents": the asking
// price at the moment a unit disappeared. Honest caveat: delisting is not a
// confirmed rental — some listings expire or get pulled. Filter state (hood /
// beds / page) lives in the URL so reloads and deep links restore the view.

import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useDelistedListings, useNeighborhoods } from '../api/queries';
import { AsyncState } from '../components/ui';
import { BED_OPTIONS } from '../state/filters';
import {
  bedsLabel,
  fmtDate,
  fmtInt,
  fmtSignedPct,
  fmtUsd,
} from '../utils/format';
import type { DelistedListing } from '../api/types';

const PAGE_SIZE = 25;

const HEADERS = ['Delisted', 'Title', 'Final ask', 'Δ from initial', 'DOM', 'Hood', 'Beds'];

// Median of a numeric column (nulls dropped); null when the column is empty.
function median(vals: (number | null)[]): number | null {
  const xs = vals.filter((v): v is number => v != null).sort((a, b) => a - b);
  if (!xs.length) return null;
  const m = Math.floor(xs.length / 2);
  return xs.length % 2 ? xs[m] : Math.round((xs[m - 1] + xs[m]) / 2);
}

const numParam = (v: string | null): number | undefined =>
  v && /^\d+$/.test(v) ? Number(v) : undefined;

export function Gone() {
  const { data: hoods } = useNeighborhoods();
  const [params, setParams] = useSearchParams();

  const hood = numParam(params.get('hood'));
  const beds = numParam(params.get('beds'));
  const page = Math.max(1, numParam(params.get('page')) ?? 1);

  // Merge a patch into the URL; any filter change resets to page 1.
  const update = (patch: Record<string, number | undefined>) => {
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
      { replace: true },
    );
  };

  const { data, isLoading, isError } = useDelistedListings({
    hood,
    beds,
    status: 'delisted',
    page,
  });

  const rows = data?.data ?? [];
  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  // Summary computed over the loaded page only — labeled "· this page" so the
  // scope is honest (no extra fetch to aggregate the full archive).
  const summary = useMemo(() => {
    if (!rows.length) return null;
    const withCut = rows.filter((r) => r.total_cut_pct != null && r.total_cut_pct < 0);
    return {
      medianAsk: median(rows.map((r) => r.final_price)),
      medianDom: median(rows.map((r) => r.days_on_market)),
      cutShare: withCut.length / rows.length,
    };
  }, [rows]);

  return (
    <div>
      <div className="eyebrow">Archive · Recently delisted</div>
      <h1 className="page-title">Gone — recently delisted</h1>
      <p className="page-desc">
        The closest public signal to what actually rents: asking prices the
        moment listings disappeared. Caveat — delisting isn’t a confirmed rental;
        some expire or get pulled.{' '}
        {data != null && <>{fmtInt(data.total)} listings gone.</>}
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
        <div className="field">
          <label htmlFor="g-beds">Bedrooms</label>
          <select
            id="g-beds"
            value={beds ?? ''}
            onChange={(e) =>
              update({ beds: e.target.value ? Number(e.target.value) : undefined })
            }
          >
            <option value="">All</option>
            {BED_OPTIONS.map((b) => (
              <option key={b} value={b}>
                {bedsLabel(b)}
              </option>
            ))}
          </select>
        </div>
      </div>

      {summary && (
        <div className="metrics-strip">
          <div className="metric">
            <div className="metric-label">Median final ask</div>
            <div className="metric-value">{fmtUsd(summary.medianAsk)}</div>
            <div className="metric-sub">· this page</div>
          </div>
          <div className="metric">
            <div className="metric-label">Median days on market</div>
            <div className="metric-value">
              {summary.medianDom == null ? '—' : `${summary.medianDom}d`}
            </div>
            <div className="metric-sub">· this page</div>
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
      >
        {data && (
          <>
            <div className="table-fade">
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      {HEADERS.map((h, i) => (
                        <th key={h} className={i >= 2 && i <= 4 ? 'num' : ''}>
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((l: DelistedListing) => (
                      <tr key={l.cl_post_id}>
                        <td>{fmtDate(l.delisted_at)}</td>
                        <td>
                          <a
                            className="link-title"
                            href={`/listing/${l.cl_post_id}`}
                            title={l.title}
                          >
                            {l.title}
                          </a>
                        </td>
                        <td className="num">{fmtUsd(l.final_price)}</td>
                        <td
                          className={`num ${
                            (l.total_cut_pct ?? 0) < 0 ? 'delta-cut' : ''
                          }`}
                        >
                          {fmtSignedPct(l.total_cut_pct)}
                        </td>
                        <td className="num">
                          {l.days_on_market == null ? '—' : `${l.days_on_market}d`}
                        </td>
                        <td>{l.neighborhood ?? '—'}</td>
                        <td>{bedsLabel(l.beds)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="pagination">
              <button disabled={page <= 1} onClick={() => update({ page: page - 1 })}>
                Prev
              </button>
              <span className="count">
                {page} / {totalPages}
              </span>
              <button
                disabled={page >= totalPages}
                onClick={() => update({ page: page + 1 })}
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
