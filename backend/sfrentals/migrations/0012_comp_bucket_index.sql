-- Comp-set access path (comps.ACTIVE_PRICED_SQL): the citywide comp median
-- GROUP BY (neighborhood_id, beds) and the leverage.price_position "pos"
-- self-join (queries.py) both scan active/priced/not-hidden listings bucketed
-- by (neighborhood_id, beds) and compare price. Neither the plain hood_beds
-- index (0001) nor the single-column ones cover that predicate + bucket +
-- price shape, so both queries seq-scan today. Partial index matches the
-- ACTIVE_PRICED_SQL predicate exactly so the planner can serve both from it.
CREATE INDEX IF NOT EXISTS listings_comp_bucket
  ON listings (neighborhood_id, beds, price)
  WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL;
