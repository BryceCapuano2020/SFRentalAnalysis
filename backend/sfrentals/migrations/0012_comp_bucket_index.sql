-- Comp-set access path (comps.ACTIVE_PRICED_SQL): the citywide comp median
-- GROUP BY (neighborhood_id, beds) scans active/priced/not-hidden listings
-- bucketed by (neighborhood_id, beds) and compares price. Neither the plain
-- hood_beds index (0001) nor the single-column ones cover that predicate +
-- bucket + price shape, so the query seq-scans today. Partial index matches
-- the ACTIVE_PRICED_SQL predicate exactly so the planner can serve it from here.
CREATE INDEX IF NOT EXISTS listings_comp_bucket
  ON listings (neighborhood_id, beds, price)
  WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL;
