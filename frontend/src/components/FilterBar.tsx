// Global dashboard filter bar: neighborhood, bedrooms, time window.
// State lives in the URL via useFilters.

import { useNeighborhoods } from '../api/queries';
import { WINDOWS, useFilters } from '../state/filters';
import { BedroomRangeFilter } from './BedroomRangeFilter';

const DEFAULT_WINDOW = '90d';

export function FilterBar() {
  const { filters, update } = useFilters();
  const { data: hoods } = useNeighborhoods();

  const isDirty =
    filters.hood != null ||
    filters.bedsMin != null ||
    filters.bedsMax != null ||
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

      <BedroomRangeFilter
        idPrefix="f-beds"
        value={{ bedsMin: filters.bedsMin, bedsMax: filters.bedsMax }}
        onChange={update}
      />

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
            update({
              hood: undefined,
              bedsMin: undefined,
              bedsMax: undefined,
              window: DEFAULT_WINDOW,
            })
          }
        >
          Reset
        </button>
      )}
    </div>
  );
}
