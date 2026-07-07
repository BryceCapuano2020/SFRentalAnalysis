// Listings browser: filterable/sortable paginated table, rows link to the
// Craigslist post (DESIGN.md §9). Sort + pagination handled server-side. Full
// filter state lives in the URL (see state/listingsFilters) so reloads and deep
// links restore every chip/dropdown/price/sort/page.

import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useListings, useNeighborhoods } from '../api/queries';
import { AsyncState } from '../components/ui';
import { InfoTip } from '../components/InfoTip';
import { useDebouncedValue } from '../hooks/useDebouncedValue';
import { BED_OPTIONS } from '../state/filters';
import {
  HOUSING_TYPES,
  STALE_DOM,
  filterGuard,
  sanitizePriceInput,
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

const DOM_TIP = 'Days on market — days since first tracked, to delisting or now';
const VS_MKT_TIP = 'Price vs. the market median for the same neighborhood & bed count';

const HEADERS: { label: string; key?: SortKey; num?: boolean; tip?: string }[] = [
  { label: 'Title' },
  { label: 'Price', key: 'price', num: true },
  { label: 'Beds', key: 'beds', num: true },
  { label: 'Baths', num: true },
  { label: 'Sqft', key: 'sqft', num: true },
  { label: 'Neighborhood' },
  { label: 'Posted', key: 'posted' },
  { label: 'DOM', key: 'dom', num: true, tip: DOM_TIP },
  { label: 'VS MKT', key: 'vs_market', num: true, tip: VS_MKT_TIP },
  { label: 'Δ PRICE', key: 'price_cut', num: true },
];

// Boolean quick-filter chips in the filterbar — data-driven so each is one
// row instead of a hand-copied <button> block.
type ChipKey =
  | 'concession'
  | 'drops'
  | 'stale'
  | 'reposted'
  | 'pets'
  | 'laundry'
  | 'parking'
  | 'new24';
const CHIPS: { key: ChipKey; label: string }[] = [
  { key: 'concession', label: 'Concessions' },
  { key: 'drops', label: 'Price drops' },
  { key: 'stale', label: '30+ days' },
  { key: 'reposted', label: 'Reposted' },
  { key: 'pets', label: 'Pets OK' },
  { key: 'laundry', label: 'In-unit W/D' },
  { key: 'parking', label: 'Parking' },
  { key: 'new24', label: 'New 24h' },
];

const htLabel = (t: HousingType): string => t[0].toUpperCase() + t.slice(1);

// Aggregated views must not republish the full CL title (legal — see
// REVIEW.md #18): a neutral id label here, the raw title stays one click away
// on the listing's own detail page.
const rowLabel = (l: Listing): string => `Listing #${l.cl_post_id}`;

// Title/tooltip for the fair-price gauge cell. V1 comp fallback ladder:
// vs_market_citywide marks a citywide-by-beds fallback read (the hood x beds
// bucket was too thin) — labeled SF-wide so it's never mistaken for a
// neighborhood comparison.
const vsTitle = (l: Listing): string => {
  if (l.vs_market == null) return 'Not enough comparable listings yet, even citywide';
  const dir = l.vs_market < 0 ? 'below' : l.vs_market > 0 ? 'above' : 'at';
  const n = l.comp_count ?? 0;
  const scope = l.vs_market_citywide
    ? `${n} SF-wide ${bedsLabel(l.beds)} listings — no neighborhood read yet`
    : `${n} same-bed ${l.neighborhood ?? 'neighborhood'} listings`;
  return `${fmtVsMarket(l.vs_market)} ${dir} the median of ${scope}`;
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

  // Price inputs: draft state keeps the input responsive per keystroke; only
  // the debounced value pushes to the URL filter (and re-queries). Resync the
  // draft when the URL changes externally (filter reset, back/forward nav).
  const [minDraft, setMinDraft] = useState(filters.minPrice);
  const [maxDraft, setMaxDraft] = useState(filters.maxPrice);
  useEffect(() => setMinDraft(filters.minPrice), [filters.minPrice]);
  useEffect(() => setMaxDraft(filters.maxPrice), [filters.maxPrice]);
  const debouncedMin = useDebouncedValue(minDraft, 300);
  const debouncedMax = useDebouncedValue(maxDraft, 300);
  useEffect(() => {
    if (debouncedMin !== filters.minPrice) update({ minPrice: debouncedMin });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedMin]);
  useEffect(() => {
    if (debouncedMax !== filters.maxPrice) update({ maxPrice: debouncedMax });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedMax]);

  // A deep-linked/stale `hood` id that isn't in the loaded neighborhoods list
  // must not reach the API — it'd silently show "All" in the select while
  // still filtering to a hood that can't match anything. Only fall back once
  // the list has actually loaded and confirmed the id absent; while it's
  // still loading, assume the id is valid so we don't drop it prematurely.
  const validHood = useMemo(() => {
    if (filters.hood == null) return undefined;
    if (!hoods) return filters.hood;
    return hoods.some((h) => h.id === filters.hood) ? filters.hood : undefined;
  }, [filters.hood, hoods]);

  const guard = filterGuard(filters);
  const apiFilter = useMemo(
    () => toApiFilter({ ...filters, hood: validHood }),
    [filters, validHood],
  );
  // Skip the request entirely for contradictory selections.
  const { data, isLoading, isError } = useListings(apiFilter, guard === null);

  const onSort = (k?: SortKey) => {
    if (!k) return;
    if (k === filters.sortKey) update({ sortDesc: !filters.sortDesc });
    else update({ sortKey: k, sortDesc: true });
  };

  // Honest, filter-specific copy for the zero-result state (undefined = default).
  const emptyMessage = filters.drops
    ? 'No price cuts recorded yet'
    : filters.stale
    ? 'No listings tracked 30+ days yet'
    : undefined;

  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  // A stale/out-of-range `page` (old bookmark, hand-edited `?page=9999`) would
  // otherwise dead-end on a contentless empty state with no way back, while the
  // header still reports the real total — clamp to the last valid page once
  // it's known. Replace (not push) so this correction doesn't itself become a
  // Back-button stop.
  useEffect(() => {
    if (data && filters.page > totalPages) update({ page: totalPages });
  }, [data, filters.page, totalPages, update]);

  return (
    <div>
      <h1 className="page-title">Listings</h1>
      <p className="page-desc">
        Clean listings only — scams are gated at ingest. Open a listing for
        the original Craigslist post.
      </p>

      <div className="filterbar">
        <div className="field">
          <label htmlFor="l-hood">Neighborhood</label>
          <select
            id="l-hood"
            value={validHood ?? ''}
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
            value={minDraft}
            onChange={(e) => setMinDraft(sanitizePriceInput(e.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="l-max">Max price</label>
          <input
            id="l-max"
            type="number"
            placeholder="Any"
            value={maxDraft}
            onChange={(e) => setMaxDraft(sanitizePriceInput(e.target.value))}
          />
        </div>
        {CHIPS.map(({ key, label }) => (
          <button
            key={key}
            type="button"
            className={`filter-chip ${filters[key] ? 'active' : ''}`}
            aria-pressed={filters[key]}
            onClick={() => update({ [key]: !filters[key] })}
          >
            {label}
          </button>
        ))}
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
          skeletonProps={{ rows: PAGE_SIZE }}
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
                              scope="col"
                              className={h.num ? 'num' : ''}
                              aria-sort={ariaSort}
                            >
                              {h.key ? (
                                <button
                                  type="button"
                                  className="sortable"
                                  onClick={() => onSort(h.key)}
                                  onKeyDown={(e) => {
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
                                </button>
                              ) : (
                                h.label
                              )}
                              {h.tip && (
                                <InfoTip label={`What is ${h.label}?`}>{h.tip}</InfoTip>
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
                          </td>
                          <td className="num">{fmtUsd(l.price)}</td>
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
                  onClick={() => update({ page: filters.page - 1 }, { replace: false })}
                >
                  Prev
                </button>
                <span className="count">
                  {filters.page} / {totalPages}
                </span>
                <button
                  disabled={filters.page >= totalPages}
                  onClick={() => update({ page: filters.page + 1 }, { replace: false })}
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
