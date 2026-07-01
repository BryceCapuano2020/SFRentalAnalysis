// Global dashboard filter bar: neighborhood, bedrooms, time window.
// State lives in the URL via useFilters.

import { useNeighborhoods } from '../api/queries';
import { BED_OPTIONS, WINDOWS, useFilters } from '../state/filters';
import { bedsLabel } from '../utils/format';

export function FilterBar() {
  const { filters, update } = useFilters();
  const { data: hoods } = useNeighborhoods();

  return (
    <div className="filterbar">
      <div className="field">
        <label htmlFor="f-hood">Neighborhood</label>
        <select
          id="f-hood"
          value={filters.hood ?? ''}
          onChange={(e) =>
            update({ hood: e.target.value ? Number(e.target.value) : undefined })
          }
        >
          <option value="">All neighborhoods</option>
          {hoods?.map((h) => (
            <option key={h.id} value={h.id}>
              {h.name}
            </option>
          ))}
        </select>
      </div>

      <div className="field">
        <label htmlFor="f-beds">Bedrooms</label>
        <select
          id="f-beds"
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
        <label>Time window</label>
        <div className="segmented" role="group" aria-label="Time window">
          {WINDOWS.map((w) => (
            <button
              key={w}
              className={filters.window === w ? 'active' : ''}
              onClick={() => update({ window: w })}
            >
              {w}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
