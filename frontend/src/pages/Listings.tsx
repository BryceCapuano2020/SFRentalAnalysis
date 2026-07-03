// Listings browser: filterable/sortable paginated table, rows link to the
// Craigslist post (DESIGN.md §9). Sort + pagination handled server-side.

import { useMemo, useState } from 'react';
import { useListings, useNeighborhoods } from '../api/queries';
import { AsyncState } from '../components/ui';
import { BED_OPTIONS } from '../state/filters';
import type { ListingSort, ListingsFilter } from '../api/types';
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
import type { Listing } from '../api/types';

type SortKey =
  | 'price'
  | 'beds'
  | 'sqft'
  | 'posted'
  | 'dom'
  | 'vs_market'
  | 'price_cut';
const HEADERS: { label: string; key?: SortKey; num?: boolean }[] = [
  { label: 'Title' },
  { label: 'Price', key: 'price', num: true },
  { label: 'Beds', key: 'beds', num: true },
  { label: 'Baths', num: true },
  { label: 'Sqft', key: 'sqft', num: true },
  { label: 'Neighborhood' },
  { label: 'Posted', key: 'posted' },
  { label: 'DOM', key: 'dom', num: true },
  { label: 'VS MKT', key: 'vs_market', num: true },
  { label: 'Δ PRICE', key: 'price_cut', num: true },
];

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
// Stale-listing leverage: active >= this many days on market reads as negotiable.
const STALE_DOM = 30;

export function Listings() {
  const { data: hoods } = useNeighborhoods();
  const [hood, setHood] = useState<number | undefined>();
  const [beds, setBeds] = useState<number | undefined>();
  const [minPrice, setMinPrice] = useState<string>('');
  const [maxPrice, setMaxPrice] = useState<string>('');
  const [hasConcession, setHasConcession] = useState(false);
  const [goodValue, setGoodValue] = useState(false);
  const [priceDrops, setPriceDrops] = useState(false);
  const [new24, setNew24] = useState(false);
  const [stale, setStale] = useState(false);
  const [reposted, setReposted] = useState(false);
  const [petsOk, setPetsOk] = useState(false);
  const [sortKey, setSortKey] = useState<SortKey>('posted');
  const [sortDesc, setSortDesc] = useState(true);
  const [page, setPage] = useState(1);

  const filter: ListingsFilter = useMemo(
    () => ({
      hood,
      beds,
      min_price: minPrice ? Number(minPrice) : undefined,
      max_price: maxPrice ? Number(maxPrice) : undefined,
      has_concession: hasConcession || undefined,
      has_price_cut: priceDrops || undefined,
      value: goodValue ? 'good' : undefined,
      first_seen_hours: new24 ? 24 : undefined,
      min_dom: stale ? STALE_DOM : undefined,
      reposted: reposted || undefined,
      pets: petsOk ? 'any' : undefined,
      sort: `${sortDesc ? '-' : ''}${sortKey}` as ListingSort,
      page,
    }),
    [hood, beds, minPrice, maxPrice, hasConcession, goodValue, priceDrops, new24, stale, reposted, petsOk, sortKey, sortDesc, page],
  );

  // Deep-link to the RSS feed with the current hood/beds/max-price/concession
  // filters; params ordered deterministically to match the feed contract.
  const rssHref = useMemo(() => {
    const p = new URLSearchParams();
    if (hood !== undefined) p.set('hood', String(hood));
    if (beds !== undefined) p.set('beds', String(beds));
    if (maxPrice) p.set('max_price', maxPrice);
    if (hasConcession) p.set('has_concession', 'true');
    const qs = p.toString();
    return `/feeds/listings.rss${qs ? `?${qs}` : ''}`;
  }, [hood, beds, maxPrice, hasConcession]);

  const { data, isLoading, isError } = useListings(filter);

  const onSort = (k?: SortKey) => {
    if (!k) return;
    if (k === sortKey) setSortDesc((d) => !d);
    else {
      setSortKey(k);
      setSortDesc(true);
    }
    setPage(1);
  };

  const totalPages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const resetPage = () => setPage(1);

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
            value={hood ?? ''}
            onChange={(e) => {
              setHood(e.target.value ? Number(e.target.value) : undefined);
              resetPage();
            }}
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
            value={beds ?? ''}
            onChange={(e) => {
              setBeds(e.target.value ? Number(e.target.value) : undefined);
              resetPage();
            }}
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
          <label htmlFor="l-min">Min price</label>
          <input
            id="l-min"
            type="number"
            placeholder="0"
            value={minPrice}
            onChange={(e) => {
              setMinPrice(e.target.value);
              resetPage();
            }}
          />
        </div>
        <div className="field">
          <label htmlFor="l-max">Max price</label>
          <input
            id="l-max"
            type="number"
            placeholder="Any"
            value={maxPrice}
            onChange={(e) => {
              setMaxPrice(e.target.value);
              resetPage();
            }}
          />
        </div>
        <div className="field check">
          <input
            id="l-concession"
            type="checkbox"
            checked={hasConcession}
            onChange={(e) => {
              setHasConcession(e.target.checked);
              resetPage();
            }}
          />
          <label htmlFor="l-concession">Concessions</label>
        </div>
        <button
          type="button"
          className={`filter-chip ${goodValue ? 'active' : ''}`}
          aria-pressed={goodValue}
          onClick={() => {
            setGoodValue((v) => !v);
            resetPage();
          }}
        >
          Good value
        </button>
        <button
          type="button"
          className={`filter-chip ${priceDrops ? 'active' : ''}`}
          aria-pressed={priceDrops}
          onClick={() => {
            setPriceDrops((v) => !v);
            resetPage();
          }}
        >
          Price drops
        </button>
        <button
          type="button"
          className={`filter-chip ${stale ? 'active' : ''}`}
          aria-pressed={stale}
          onClick={() => {
            setStale((v) => !v);
            resetPage();
          }}
        >
          30+ days
        </button>
        <button
          type="button"
          className={`filter-chip ${reposted ? 'active' : ''}`}
          aria-pressed={reposted}
          onClick={() => {
            setReposted((v) => !v);
            resetPage();
          }}
        >
          Reposted
        </button>
        <button
          type="button"
          className={`filter-chip ${petsOk ? 'active' : ''}`}
          aria-pressed={petsOk}
          onClick={() => {
            setPetsOk((v) => !v);
            resetPage();
          }}
        >
          Pets OK
        </button>
        <div className="field check">
          <input
            id="l-new24"
            type="checkbox"
            checked={new24}
            onChange={(e) => {
              setNew24(e.target.checked);
              resetPage();
            }}
          />
          <label htmlFor="l-new24">New 24h</label>
        </div>
        <a
          className="rss-link"
          href={rssHref}
          target="_blank"
          rel="noreferrer"
          title="Subscribe to new listings (RSS)"
          aria-label="RSS feed for the current filters"
        >
          RSS
        </a>
      </div>

      <AsyncState
        isLoading={isLoading}
        isError={isError}
        isEmpty={data?.data.length === 0}
      >
        {data && (
          <>
            <div className="table-fade">
              <div className="table-wrap">
                <table>
                <thead>
                  <tr>
                    {HEADERS.map((h) => (
                      <th
                        key={h.label}
                        className={`${h.key ? 'sortable' : ''} ${h.num ? 'num' : ''}`}
                        onClick={() => onSort(h.key)}
                      >
                        {h.label}
                        {h.key === sortKey && (
                          <span className="arrow">{sortDesc ? '▼' : '▲'}</span>
                        )}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.data.map((l) => (
                    <tr key={l.cl_post_id}>
                      <td>
                        <a
                          className="link-title"
                          href={l.url}
                          target="_blank"
                          rel="noreferrer"
                          title={l.title}
                        >
                          {l.title}
                        </a>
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
                      </td>
                      <td className="num">{fmtUsd(l.price)}</td>
                      <td className="num">{bedsLabel(l.beds)}</td>
                      <td className="num">{l.baths ?? '—'}</td>
                      <td className="num">{fmtInt(l.sqft)}</td>
                      <td>{l.neighborhood ?? '—'}</td>
                      <td>{fmtDate(l.posted_at)}</td>
                      <td
                        className={`num ${
                          (l.days_on_market ?? 0) >= STALE_DOM ? 'dom-stale' : ''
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
            <div className="pagination">
              <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
                Prev
              </button>
              <span className="count">
                {page} / {totalPages}
              </span>
              <button
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </button>
              <span className="total">{fmtInt(data.total)} listings</span>
            </div>
          </>
        )}
      </AsyncState>
    </div>
  );
}
