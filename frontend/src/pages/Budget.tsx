// Budget explorer — "What does $X get me?". A monthly budget maps to what it
// buys across SF's active market: share affordable, affordability by
// neighborhood, beds mix under budget, and median size vs the whole market.
// State is URL-serialized like the dashboard filters (DESIGN.md §9).

import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import type { ECElementEvent } from 'echarts';
import { Chart } from '../components/Chart';
import { AsyncState, Card } from '../components/ui';
import { useDebouncedValue } from '../hooks/useDebouncedValue';
import {
  budgetBedsOption,
  budgetHoodOption,
  budgetSqftOption,
} from '../components/charts/options';
import { useBudget } from '../api/queries';
import { BED_OPTIONS } from '../state/filters';
import { BUDGET_PRESETS, useBudgetState } from '../state/budget';
import { bedsLabel, fmtInt, fmtPct, fmtUsd } from '../utils/format';

export function Budget() {
  const { state, update } = useBudgetState();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [draft, setDraft] = useState(String(state.maxPrice));

  // reflect URL-driven changes (presets, deep links) back into the input.
  useEffect(() => setDraft(String(state.maxPrice)), [state.maxPrice]);

  // Invalid max_price (?max_price=-100 / abc) silently falls back to the default
  // but leaves the dirty param in the URL — rewrite it to the sanitized value.
  useEffect(() => {
    const raw = params.get('max_price');
    if (raw != null && !(/^\d+$/.test(raw) && Number(raw) > 0)) {
      update({ maxPrice: state.maxPrice });
    }
  }, [params, state.maxPrice, update]);

  // debounce free typing into the URL/query so we don't refetch per keystroke.
  // Read maxPrice via a ref (not a dep) — this effect must fire only when the
  // user's own typing (debouncedDraft) changes, never when maxPrice moves for
  // another reason (e.g. a preset click), or it'll push the stale draft back
  // over the click before draft has a chance to resync.
  const maxPriceRef = useRef(state.maxPrice);
  maxPriceRef.current = state.maxPrice;
  const debouncedDraft = useDebouncedValue(draft, 350);
  useEffect(() => {
    const n = Number(debouncedDraft);
    if (!debouncedDraft || !Number.isFinite(n) || n <= 0) return;
    const rounded = Math.round(n);
    if (rounded === maxPriceRef.current) return;
    update({ maxPrice: rounded });
  }, [debouncedDraft, update]);

  const { data, isLoading, isError } = useBudget({
    max_price: state.maxPrice,
    beds: state.beds,
  });

  // Bar click → pre-filtered Listings. The chart's y-axis category is the
  // neighborhood name; resolve it back to an id via the source response.
  // Memoized so echarts-for-react doesn't rebind listeners on every keystroke.
  const hoodBarEvents = useMemo(
    () => ({
      click: (p: ECElementEvent) => {
        const hood = data?.neighborhoods.find((h) => h.name === p.name);
        if (!hood) return;
        const qs = new URLSearchParams({
          hood: String(hood.neighborhood_id),
          max: String(state.maxPrice),
        });
        if (state.beds !== undefined) qs.set('beds', String(state.beds));
        navigate(`/listings?${qs.toString()}`);
      },
    }),
    [data, state.maxPrice, state.beds, navigate],
  );

  // CTA target: same Listings pre-filter convention as the bar drill-through above.
  const listingsHref = useMemo(() => {
    const qs = new URLSearchParams({ max: String(state.maxPrice) });
    if (state.beds !== undefined) qs.set('beds', String(state.beds));
    return `/listings?${qs.toString()}`;
  }, [state.maxPrice, state.beds]);

  // Chart.tsx uses notMerge — memoize on data so re-renders (draft typing,
  // preset clicks before the debounce lands) don't force a chart rebuild.
  const hoodChartOption = useMemo(() => data && budgetHoodOption(data), [data]);
  const bedsChartOption = useMemo(() => data && budgetBedsOption(data), [data]);
  const sqftChartOption = useMemo(() => data && budgetSqftOption(data), [data]);

  return (
    <div>
      <h1 className="page-title">Budget Explorer</h1>
      <p className="page-desc">
        What does your monthly budget get you across San Francisco? Affordability
        is measured over active listings{' '}
        {state.beds !== undefined ? `· ${bedsLabel(state.beds)}` : '· all beds'}.
      </p>

      <div className="filterbar">
        <div className="field">
          <label htmlFor="b-budget">Monthly budget</label>
          <div className="input-prefix">
            <span>$</span>
            <input
              id="b-budget"
              type="number"
              inputMode="numeric"
              min={0}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
          </div>
        </div>
        <div className="field field-presets">
          <label>Quick pick</label>
          <div className="segmented" role="group" aria-label="Budget presets">
            {BUDGET_PRESETS.map((p) => (
              <button
                key={p}
                className={state.maxPrice === p ? 'active' : ''}
                onClick={() => update({ maxPrice: p })}
              >
                {fmtUsd(p)}
              </button>
            ))}
          </div>
        </div>
        <div className="field">
          <label htmlFor="b-beds">Bedrooms</label>
          <select
            id="b-beds"
            value={state.beds ?? ''}
            onChange={(e) =>
              update({
                beds: e.target.value ? Number(e.target.value) : undefined,
              })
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

      <AsyncState
        isLoading={isLoading}
        isError={isError}
        isEmpty={!!data && data.total_active === 0}
        skeleton="chart"
      >
        {data && (
          <>
            <div className="budget-headline">
              <span className="lead">
                <span className="figure">{fmtInt(data.affordable)}</span> of{' '}
                <span className="figure">{fmtInt(data.total_active)}</span>{' '}
                active listings fit {fmtUsd(state.maxPrice)}/mo
              </span>
              <span className="hero">{fmtPct(data.affordable_pct)}</span>
              <span className="muted">of the market</span>
            </div>

            <Link to={listingsHref} className="budget-cta">
              See all listings under {fmtUsd(state.maxPrice)}
            </Link>

            <div className="grid">
              <Card
                title="Affordable by neighborhood"
                sub="share of listings within budget"
                span={8}
              >
                <AsyncState
                  isLoading={false}
                  isError={false}
                  isEmpty={!data.neighborhoods.length || data.affordable === 0}
                >
                  <Chart
                    option={hoodChartOption!}
                    height={460}
                    onEvents={hoodBarEvents}
                    ariaLabel="Share of listings affordable by neighborhood"
                  />
                </AsyncState>
              </Card>

              <div
                className="col-4"
                style={{ display: 'flex', flexDirection: 'column', gap: 16 }}
              >
                <Card title="Beds under budget" sub="affordable mix" span={12}>
                  <AsyncState
                    isLoading={false}
                    isError={false}
                    isEmpty={!data.beds_mix.length}
                  >
                    <Chart
                      option={bedsChartOption!}
                      height={210}
                      ariaLabel="Bedroom mix of affordable listings"
                    />
                  </AsyncState>
                </Card>

                <Card
                  title="Median size"
                  sub={
                    data.median_sqft_affordable != null
                      ? `${fmtInt(data.median_sqft_affordable)} vs ${fmtInt(
                          data.median_sqft_overall,
                        )} sqft`
                      : 'sqft'
                  }
                  span={12}
                >
                  <AsyncState
                    isLoading={false}
                    isError={false}
                    isEmpty={data.median_sqft_affordable == null}
                  >
                    <Chart
                      option={sqftChartOption!}
                      height={210}
                      ariaLabel="Median size: affordable vs overall listings"
                    />
                  </AsyncState>
                </Card>
              </div>
            </div>
          </>
        )}
      </AsyncState>
    </div>
  );
}
