// Neighborhood comparison table: median rent, $/sqft, inventory, WoW change.
// Client-side sortable (data is a small snapshot).

import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import type { NeighborhoodStat } from '../api/types';
import type { BedsRange } from '../state/filters';
import { fmtDelta, fmtInt, fmtUsd, fmtUsd2 } from '../utils/format';
import { InfoTip } from './InfoTip';

// Drill-through target: pre-filter Listings by neighborhood (+ beds range, if
// set). Uses the Listings page's own bmin/bmax URL keys.
export const hoodHref = (neighborhoodId: number, beds?: BedsRange): string => {
  const q = new URLSearchParams({ hood: String(neighborhoodId) });
  if (beds?.bedsMin !== undefined) q.set('bmin', String(beds.bedsMin));
  if (beds?.bedsMax !== undefined) q.set('bmax', String(beds.bedsMax));
  return `/listings?${q.toString()}`;
};

type Key = keyof Pick<
  NeighborhoodStat,
  'name' | 'median_rent' | 'median_ppsf' | 'inventory' | 'wow_change'
>;

const COLS: { key: Key; label: string; num: boolean; title?: string; tip?: React.ReactNode }[] = [
  { key: 'name', label: 'Neighborhood', num: false },
  { key: 'median_rent', label: 'Median rent', num: true },
  { key: 'median_ppsf', label: '$/sqft', num: true },
  { key: 'inventory', label: 'Inventory', num: true },
  {
    key: 'wow_change', label: 'Weekly change', num: true,
    // Deliberately NOT "change in the median rent at left": that's the
    // standing active-inventory median, while WoW tracks a narrower,
    // different population (this week's vs last week's newly-listed asking
    // prices) — see api/types.ts NeighborhoodStat.wow_change.
    title: 'Week-over-week change in the median asking price of newly-listed units',
    tip: 'Change from last week in the typical asking price of newly-listed units here. It tracks new listings only, so it can move differently from the Median rent column, which reflects all active listings.',
  },
];

// WoW has data only once a prior week exists; until then every value is null
// and the column is dead weight — drop it.
export const hasWow = (rows: NeighborhoodStat[]): boolean =>
  rows.some((r) => r.wow_change != null);

export function sortStats(
  rows: NeighborhoodStat[],
  key: Key,
  dir: 'asc' | 'desc',
): NeighborhoodStat[] {
  const mul = dir === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const av = a[key];
    const bv = b[key];
    if (typeof av === 'string' && typeof bv === 'string')
      return av.localeCompare(bv) * mul;
    // Missing values (null $/sqft, null WoW) always sink last, either direction.
    if (av == null && bv == null) return 0;
    if (av == null) return 1;
    if (bv == null) return -1;
    return ((av as number) - (bv as number)) * mul;
  });
}

// Below this inventory a median rests on too few listings to trust — dim it.
const THIN_SAMPLE = 5;
// Dim + tooltip for medians backed by a thin sample.
const thinCell = (thin: boolean) =>
  thin
    ? { style: { color: 'var(--faint)' }, title: 'thin sample (n < 5)' }
    : {};

// WoW dimming: same THIN_SAMPLE bar as median_rent/$/sqft, applied to EACH
// weekly bucket (not total inventory — see api/types.ts NeighborhoodStat).
// The backend already hard-suppresses (wow_change: null) below its own,
// lower floor (NEIGHBORHOOD_WOW_MIN_SAMPLE); this dims the marginal band
// between that floor and THIN_SAMPLE where a value still renders but rests on
// a thin count, and always surfaces the n's so the reason is legible.
const wowCell = (r: NeighborhoodStat) => {
  const thin = r.n_this_week < THIN_SAMPLE || r.n_last_week < THIN_SAMPLE;
  const title = thin
    ? `thin sample (new listings: this week n=${r.n_this_week}, last week n=${r.n_last_week})`
    : `new listings: this week n=${r.n_this_week}, last week n=${r.n_last_week}`;
  return thin ? { style: { color: 'var(--faint)' }, title } : { title };
};

export function NeighborhoodTable({
  rows,
  selectedHood,
  bedsMin,
  bedsMax,
}: {
  rows: NeighborhoodStat[];
  selectedHood?: number;
  bedsMin?: number;
  bedsMax?: number;
}) {
  const beds: BedsRange = { bedsMin, bedsMax };
  const navigate = useNavigate();
  const [key, setKey] = useState<Key>('median_rent');
  const [dir, setDir] = useState<'asc' | 'desc'>('desc');

  const sorted = useMemo(() => sortStats(rows, key, dir), [rows, key, dir]);
  const showWow = useMemo(() => hasWow(rows), [rows]);
  const cols = showWow ? COLS : COLS.filter((c) => c.key !== 'wow_change');

  const onSort = (k: Key) => {
    if (k === key) setDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    else {
      setKey(k);
      setDir(k === 'name' ? 'asc' : 'desc');
    }
  };

  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            {cols.map((c) => (
              <th
                key={c.key}
                scope="col"
                className={c.num ? 'num' : ''}
                aria-sort={key === c.key ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}
                title={c.title}
              >
                <button
                  type="button"
                  className="sortable"
                  onClick={() => onSort(c.key)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSort(c.key);
                    }
                  }}
                >
                  {c.label}
                  {key === c.key && (
                    <span className="arrow">{dir === 'asc' ? '▲' : '▼'}</span>
                  )}
                </button>
                {c.tip && (
                  <InfoTip label={`What is ${c.label}?`}>{c.tip}</InfoTip>
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r) => {
            const thin = r.inventory < THIN_SAMPLE;
            const selected = r.neighborhood_id === selectedHood;
            const go = () => navigate(hoodHref(r.neighborhood_id, beds));
            return (
              <tr
                key={r.neighborhood_id}
                onClick={go}
                style={{
                  cursor: 'pointer',
                  ...(selected ? { background: 'var(--pine-wash)' } : {}),
                }}
              >
                <td>
                  <Link
                    className="link-title"
                    to={hoodHref(r.neighborhood_id, beds)}
                    onClick={(e) => e.stopPropagation()}
                  >
                    {r.name}
                  </Link>
                </td>
                <td className="num" {...thinCell(thin)}>
                  {fmtUsd(r.median_rent)}
                </td>
                <td className="num" {...thinCell(thin)}>
                  {fmtUsd2(r.median_ppsf)}
                </td>
                <td className="num" {...thinCell(thin)}>
                  {fmtInt(r.inventory)}
                </td>
                {showWow && (
                  <td
                    className={`num ${
                      r.wow_change == null
                        ? ''
                        : r.wow_change >= 0
                          ? 'delta-up'
                          : 'delta-down'
                    }`}
                    {...wowCell(r)}
                  >
                    {fmtDelta(r.wow_change)}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
