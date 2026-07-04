// Listings browser: filterable/sortable paginated table, rows link to the
// Craigslist post (DESIGN.md §9). Sort + pagination handled server-side. Full
// filter state lives in the URL (see state/listingsFilters) so reloads and deep
// links restore every chip/dropdown/price/sort/page.

import { useMemo } from 'react';
import { Link } from 'react-router-dom';
import { useListings, useNeighborhoods } from '../api/queries';
import { AsyncState } from '../components/ui';
import { BED_OPTIONS } from '../state/filters';
import {
  HOUSING_TYPES,
  STALE_DOM,
  filterGuard,
  hasNonLeverageFilter,
  toApiFilter,
  useListingFilters,
  type SortKey,
} from '../state/listingsFilters';
import {
  bedsLabel,
  concessionLabel,
  daysSince,
  fmtDate,
  fmtInt,
  fmtPriceCut,
  fmtUsd,
  fmtVsMarket,
  vsMarketClass,
} from '../utils/format';
import type { HousingType, Listing } from '../api/types';

const LEVERAGE_TITLE =
  'Negotiation leverage: strong / moderate / limited — from time-on-market, ' +
  'cuts, reposts, and price position; see any listing page for the breakdown';
const DOM_TITLE = 'DOM = Days on market — days since first tracked, to delisting or now';
const VS_MKT_TITLE =
  'VS MKT = price vs. the market median for the same neighborhood & bed count';

// Leverage sits right after Price so it stays inside the visible pane on narrow
// screens (it was the last of 11 columns, unreachable at ≤768px).
const HEADERS: { label: string; key?: SortKey; num?: boolean; title?: string }[] = [
  { label: 'Title' },
  { label: 'Price', key: 'price', num: true },
  { label: 'Leverage', key: 'lev', title: LEVERAGE_TITLE },
  { label: 'Beds', key: 'beds', num: true },
  { label: 'Baths', num: true },
  { label: 'Sqft', key: 'sqft', num: true },
  { label: 'Neighborhood' },
  { label: 'Posted', key: 'posted' },
  { label: 'DOM', key: 'dom', num: true, title: DOM_TITLE },
  { label: 'VS MKT', key: 'vs_market', num: true, title: VS_MKT_TITLE },
  { label: 'Δ PRICE', key: 'price_cut', num: true },
];

const LEVERAGE_LABELS = {
  strong: 'Strong',
  moderate: 'Moderate',
  limited: 'Limited',
} as const;

// Negotiation-leverage cell: compact tier chip (pine/amber/faint); null → dim —.
const leverageCell = (l: Listing) => {
  const t = l.leverage_tier;
  if (t == null)
    return (
      <span className="lev-none" title="Not enough data to score leverage yet">
        —
      </span>
    );
  return (
    <span
      className={`lev-chip lev-${t}`}
      title="negotiation leverage — see listing page for components"
    >
      {LEVERAGE_LABELS[t]}
    </span>
  );
};

const htLabel = (t: HousingType): string => t[0].toUpperCase() + t.slice(1);

// Aggregated views must not republish the full CL title (legal — see
// REVIEW.md #18): a neutral id label here, the raw title stays one click away
// on the listing's own detail page.
const rowLabel = (l: Listing): string => `Listing #${l.cl_post_id}`;

// Title/tooltip for the fair-price gauge cell.
const vsTitle = (l: Listing): string => {
  if (l.vs_market == null)
    return 'No comparable same-bed listings in this neighborhood yet';
  const dir = l.vs_market < 0 ? 'below' : l.vs_market > 0 ? 'above' : 'at';
  const n = l.comp_count ?? 0;
  return `${fmtVsMarket(l.vs_market)} ${dir} the median of ${n} same-bed ${
    l.neighborhood ?? 'neighborhood'
  } listings`;
};

// Title/tooltip for the price-drop cell.
const cutTitle = (l: Listing): string =>
  l.price_cut == null
    ? 'No price drop on the latest change'
    : `Dropped ${fmtPriceCut(l.price_cut)} on ${fmtDate(l.price_cut.since)}`;

// Tooltip for the reposted badge: true time on market from the group's earliest post.
const repostTitle = (l: Listing): string =>
  `first posted ${fmtDate(l.group_first_seen)} — total time on market ${daysSince(
    l.group_first_seen,
  )}d`;

const PAGE_SIZE = 25;

export function Listings() {
  const { data: hoods } = useNeighborhoods();
  const { filters, update } = useListingFilters();

  const guard = filterGuard(filters);
  const apiFilter = useMemo(() => toApiFilter(filters), [filters]);
  // Skip the request entirely for contradictory selections.
  const { data, isLoading, isError } = useListings(apiFilter, guard === null);

  const onSort = (k?: SortKey) => {
    if (!k) return;
    if (k === filters.sortKey) update({ sortDesc: !filters.sortDesc });
    else update({ sortKey: k, sortDesc: true });
  };

  // Honest, filter-specific copy for the zero-result state (undefined = default).
  // For the leverage case, disclose when a hood/beds/etc. filter is also stacked
  // so the empty result doesn't look like "no strong-leverage listings exist."
  const emptyMessage = filters.leverage
    ? `No strong-leverage listings match${
        hasNonLeverageFilter(filters) ? ' with the other filters applied' : ''
      }`
    : filters.drops
    ? 'No price cuts recorded yet'
    : filters.stale
    ? 'No listings tracked 30+ days yet'
    : undefined;

  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  return (
    <div>
      <h1 className="page-title">Listings</h1>
      <p className="page-desc">
        Clean listings only — scams are gated at ingest. Rows link to the
        original Craigslist post.
      </p>

      <div className="filterbar">
        <div className="field">
          <label htmlFor="l-hood">Neighborhood</label>
          <select
            id="l-hood"
            value={filters.hood ?? ''}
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
          <label htmlFor="l-beds">Bedrooms</label>
          <select
            id="l-beds"
            value={filters.beds ?? ''}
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
        <div className="field">
          <label htmlFor="l-htype">Housing type</label>
          <select
            id="l-htype"
            value={filters.housingType ?? ''}
            onChange={(e) =>
              update({ housingType: (e.target.value || undefined) as HousingType | undefined })
            }
          >
            <option value="">All</option>
            {HOUSING_TYPES.map((t) => (
              <option key={t} value={t}>
                {htLabel(t)}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="l-min">Min price</label>
          <input
            id="l-min"
            type="number"
            placeholder="0"
            value={filters.minPrice}
            onChange={(e) => update({ minPrice: e.target.value })}
          />
        </div>
        <div className="field">
          <label htmlFor="l-max">Max price</label>
          <input
            id="l-max"
            type="number"
            placeholder="Any"
            value={filters.maxPrice}
            onChange={(e) => update({ maxPrice: e.target.value })}
          />
        </div>
        <button
          type="button"
          className={`filter-chip ${filters.concession ? 'active' : ''}`}
          aria-pressed={filters.concession}
          onClick={() => update({ concession: !filters.concession })}
        >
          Concessions
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.value ? 'active' : ''}`}
          aria-pressed={filters.value}
          onClick={() => update({ value: !filters.value })}
        >
          Good value
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.drops ? 'active' : ''}`}
          aria-pressed={filters.drops}
          onClick={() => update({ drops: !filters.drops })}
        >
          Price drops
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.stale ? 'active' : ''}`}
          aria-pressed={filters.stale}
          onClick={() => update({ stale: !filters.stale })}
        >
          30+ days
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.reposted ? 'active' : ''}`}
          aria-pressed={filters.reposted}
          onClick={() => update({ reposted: !filters.reposted })}
        >
          Reposted
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.pets ? 'active' : ''}`}
          aria-pressed={filters.pets}
          onClick={() => update({ pets: !filters.pets })}
        >
          Pets OK
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.laundry ? 'active' : ''}`}
          aria-pressed={filters.laundry}
          onClick={() => update({ laundry: !filters.laundry })}
        >
          In-unit W/D
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.parking ? 'active' : ''}`}
          aria-pressed={filters.parking}
          onClick={() => update({ parking: !filters.parking })}
        >
          Parking
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.new24 ? 'active' : ''}`}
          aria-pressed={filters.new24}
          onClick={() => update({ new24: !filters.new24 })}
        >
          New 24h
        </button>
        <button
          type="button"
          className={`filter-chip ${filters.leverage ? 'active' : ''}`}
          aria-pressed={filters.leverage}
          onClick={() => update({ leverage: !filters.leverage })}
        >
          Strong leverage
        </button>
      </div>

      {guard ? (
        <div className="state warn">
          {guard === 'exclusive'
            ? 'These filters are mutually exclusive — New 24h and 30+ days can’t both match a listing.'
            : 'Min price is above max price — widen the range to see listings.'}
        </div>
      ) : (
        <AsyncState
          isLoading={isLoading}
          isError={isError}
          isEmpty={data?.data.length === 0}
          emptyMessage={emptyMessage}
          skeleton="table"
        >
          {data && (
            <>
              <div className="table-fade listings-fade">
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        {HEADERS.map((h) => {
                          const sorted = h.key === filters.sortKey;
                          const ariaSort = !h.key
                            ? undefined
                            : sorted
                              ? filters.sortDesc
                                ? 'descending'
                                : 'ascending'
                              : 'none';
                          return (
                            <th
                              key={h.label}
                              className={`${h.key ? 'sortable' : ''} ${h.num ? 'num' : ''}`}
                              title={h.title}
                              aria-sort={ariaSort}
                              tabIndex={h.key ? 0 : undefined}
                              role={h.key ? 'button' : undefined}
                              onClick={() => onSort(h.key)}
                              onKeyDown={(e) => {
                                if (!h.key) return;
                                if (e.key === 'Enter' || e.key === ' ') {
                                  e.preventDefault();
                                  onSort(h.key);
                                }
                              }}
                            >
                              {h.label}
                              {sorted && (
                                <span className="arrow">
                                  {filters.sortDesc ? '▼' : '▲'}
                                </span>
                              )}
                            </th>
                          );
                        })}
                      </tr>
                    </thead>
                    <tbody>
                      {data.data.map((l) => (
                        <tr key={l.cl_post_id}>
                          <td>
                            <Link className="link-title" to={`/listing/${l.cl_post_id}`}>
                              {rowLabel(l)}
                            </Link>
                            {l.concessions.map((c) => (
                              <span key={c} className="badge-concession">
                                {concessionLabel(c)}
                              </span>
                            ))}
                            {l.repost_count >= 2 && (
                              <span
                                className="badge-repost"
                                title={repostTitle(l)}
                              >
                                REPOSTED x{l.repost_count}
                              </span>
                            )}
                            <a
                              className="cl-out"
                              href={l.url}
                              target="_blank"
                              rel="noreferrer"
                              title="View original Craigslist post"
                              aria-label="View original Craigslist post"
                            >
                              ↗
                            </a>
                          </td>
                          <td className="num">{fmtUsd(l.price)}</td>
                          <td>{leverageCell(l)}</td>
                          <td className="num">{bedsLabel(l.beds)}</td>
                          <td className="num">{l.baths ?? '—'}</td>
                          <td className="num">{fmtInt(l.sqft)}</td>
                          <td>{l.neighborhood ?? '—'}</td>
                          <td>{fmtDate(l.posted_at)}</td>
                          <td
                            className={`num ${
                              (l.days_on_market ?? 0) >= STALE_DOM
                                ? 'dom-stale'
                                : ''
                            }`}
                          >
                            {l.days_on_market == null ? (
                              '—'
                            ) : (
                              <>
                                {(l.days_on_market ?? 0) >= STALE_DOM && (
                                  <span className="dom-dot" />
                                )}
                                {`${l.days_on_market}d`}
                              </>
                            )}
                          </td>
                          <td
                            className={`num ${vsMarketClass(l.vs_market)}`}
                            title={vsTitle(l)}
                          >
                            {fmtVsMarket(l.vs_market)}
                          </td>
                          <td
                            className={`num ${l.price_cut ? 'price-cut' : ''}`}
                            title={cutTitle(l)}
                          >
                            {fmtPriceCut(l.price_cut)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
              <div className="listing-cards">
                {data.data.map((l) => (
                  <div key={l.cl_post_id} className="listing-card">
                    <div className="lc-top">
                      <Link className="lc-title link-title" to={`/listing/${l.cl_post_id}`}>
                        {rowLabel(l)}
                      </Link>
                      {leverageCell(l)}
                    </div>
                    <div className="lc-price mono">{fmtUsd(l.price)}</div>
                    <div className="lc-meta">
                      <span>
                        {bedsLabel(l.beds)}
                        {l.baths != null ? ` / ${l.baths}ba` : ''}
                      </span>
                      {l.neighborhood && (
                        <>
                          {' · '}
                          <span>{l.neighborhood}</span>
                        </>
                      )}
                      {l.days_on_market != null && (
                        <>
                          {' · '}
                          <span
                            className={
                              l.days_on_market >= STALE_DOM ? 'dom-stale' : ''
                            }
                          >
                            {l.days_on_market}d
                          </span>
                        </>
                      )}
                    </div>
                    {(l.concessions.length > 0 || l.repost_count >= 2) && (
                      <div className="lc-badges">
                        {l.concessions.map((c) => (
                          <span key={c} className="badge-concession">
                            {concessionLabel(c)}
                          </span>
                        ))}
                        {l.repost_count >= 2 && (
                          <span className="badge-repost" title={repostTitle(l)}>
                            REPOSTED x{l.repost_count}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
              <div className="pagination">
                <button
                  disabled={filters.page <= 1}
                  onClick={() => update({ page: filters.page - 1 })}
                >
                  Prev
                </button>
                <span className="count">
                  {filters.page} / {totalPages}
                </span>
                <button
                  disabled={filters.page >= totalPages}
                  onClick={() => update({ page: filters.page + 1 })}
                >
                  Next
                </button>
                <span className="total">{fmtInt(data.total)} listings</span>
              </div>
            </>
          )}
        </AsyncState>
      )}
    </div>
  );
}
