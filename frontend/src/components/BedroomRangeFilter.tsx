// Shared bedroom-range control: a Min/Max select pair over BED_OPTIONS
// (0=Studio, 5="5+" open top). Both bounds "Any" = all sizes. The single beds
// filter UI for every page — Dashboard, Listings, Budget, Map, Gone — so the
// idiom lives in exactly one place. Emits a full {bedsMin,bedsMax} patch on
// each change (both keys always present) and self-corrects an inverted pick so
// the range can never invert.

import { availableBeds } from '../api';
import { BED_OPTIONS, type BedsRange } from '../state/filters';
import { bedsLabel } from '../utils/format';

interface Props {
  value: BedsRange;
  onChange: (range: BedsRange) => void;
  // Unique id stem so multiple bars on one page keep distinct label/for wiring.
  idPrefix?: string;
}

export function BedroomRangeFilter({ value, onChange, idPrefix = 'beds' }: Props) {
  const { bedsMin, bedsMax } = value;
  const minId = `${idPrefix}-min`;
  const maxId = `${idPrefix}-max`;
  const opt = (raw: string): number | undefined =>
    raw ? Number(raw) : undefined;

  return (
    <>
      <div className="field">
        <label htmlFor={minId}>Min beds</label>
        <select
          id={minId}
          value={bedsMin ?? ''}
          onChange={(e) => {
            const min = opt(e.target.value);
            // Raise max to meet a higher min so the range stays valid.
            const max =
              min !== undefined && bedsMax !== undefined && bedsMax < min
                ? min
                : bedsMax;
            onChange({ bedsMin: min, bedsMax: max });
          }}
        >
          <option value="">Any</option>
          {(availableBeds ?? BED_OPTIONS).map((b) => (
            <option key={b} value={b}>
              {bedsLabel(b)}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor={maxId}>Max beds</label>
        <select
          id={maxId}
          value={bedsMax ?? ''}
          onChange={(e) => {
            const max = opt(e.target.value);
            // Lower min to meet a lower max so the range stays valid.
            const min =
              max !== undefined && bedsMin !== undefined && bedsMin > max
                ? max
                : bedsMin;
            onChange({ bedsMin: min, bedsMax: max });
          }}
        >
          <option value="">Any</option>
          {(availableBeds ?? BED_OPTIONS).map((b) => (
            <option key={b} value={b}>
              {bedsLabel(b)}
            </option>
          ))}
        </select>
      </div>
    </>
  );
}
