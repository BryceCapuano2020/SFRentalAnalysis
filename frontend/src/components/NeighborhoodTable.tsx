// Neighborhood comparison table: median rent, $/sqft, inventory, WoW change.
// Client-side sortable (data is a small snapshot).

import { useMemo, useState } from 'react';
import type { NeighborhoodStat } from '../api/types';
import { fmtDelta, fmtInt, fmtUsd, fmtUsd2 } from '../utils/format';

type Key = keyof Pick<
  NeighborhoodStat,
  'name' | 'median_rent' | 'median_ppsf' | 'inventory' | 'wow_change'
>;

const COLS: { key: Key; label: string; num: boolean }[] = [
  { key: 'name', label: 'Neighborhood', num: false },
  { key: 'median_rent', label: 'Median rent', num: true },
  { key: 'median_ppsf', label: '$/sqft', num: true },
  { key: 'inventory', label: 'Inventory', num: true },
  { key: 'wow_change', label: 'WoW', num: true },
];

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

export function NeighborhoodTable({ rows }: { rows: NeighborhoodStat[] }) {
  const [key, setKey] = useState<Key>('median_rent');
  const [dir, setDir] = useState<'asc' | 'desc'>('desc');

  const sorted = useMemo(() => sortStats(rows, key, dir), [rows, key, dir]);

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
            {COLS.map((c) => (
              <th
                key={c.key}
                className={`sortable ${c.num ? 'num' : ''}`}
                onClick={() => onSort(c.key)}
              >
                {c.label}
                {key === c.key && (
                  <span className="arrow">{dir === 'asc' ? '▲' : '▼'}</span>
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r) => (
            <tr key={r.neighborhood_id}>
              <td>{r.name}</td>
              <td className="num">{fmtUsd(r.median_rent)}</td>
              <td className="num">{fmtUsd2(r.median_ppsf)}</td>
              <td className="num">{fmtInt(r.inventory)}</td>
              <td
                className={`num ${
                  r.wow_change == null
                    ? ''
                    : r.wow_change >= 0
                      ? 'delta-up'
                      : 'delta-down'
                }`}
              >
                {fmtDelta(r.wow_change)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
