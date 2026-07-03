// Global dashboard filter bar: neighborhood, bedrooms, time window.
// State lives in the URL via useFilters.

import { useNeighborhoods } from '../api/queries';
import { BED_OPTIONS, WINDOWS, useFilters } from '../state/filters';
import { bedsLabel } from '../utils/format';

const DEFAULT_WINDOW = '90d';

export function FilterBar() {
  const { filters, update } = useFilters();
  const { data: hoods } = useNeighborhoods();

  const isDirty =
    filters.hood != null ||
    filters.beds != null ||
    filters.window !== DEFAULT_WINDOW;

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
              type="button"
              className={filters.window === w ? 'active' : ''}
              onClick={() => update({ window: w })}
            >
              {w}
            </button>
          ))}
        </div>
      </div>

      {isDirty && (
        <button
          type="button"
          className="filter-reset"
          onClick={() =>
            update({ hood: undefined, beds: undefined, window: DEFAULT_WINDOW })
          }
        >
          Reset
        </button>
      )}
    </div>
  );
}
