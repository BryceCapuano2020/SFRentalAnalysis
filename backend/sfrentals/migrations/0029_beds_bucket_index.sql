-- Finding E1: every beds-filtered/grouped query (trends, budget, inventory,
-- negotiation, market) filters or groups on queries.BEDS_BUCKET_SQL
-- (`LEAST(beds, 5)`), but the only beds indexes -- listings_hood_beds (0001)
-- and listings_comp_bucket (0012) -- are on the RAW beds column. The planner
-- can't seek on an expression a plain-column index doesn't cover, so each of
-- those queries fetches the whole neighborhood_id (or whole-table) row range
-- and Filters out non-matching buckets post-fetch. Expression indexes on the
-- SAME `LEAST(beds, 5)` text as BEDS_BUCKET_SQL/beds_filter_sql let the
-- planner match them automatically -- no query changes needed.
--
-- Partial predicate is `hidden_at IS NULL` only, not the narrower
-- comps.ACTIVE_PRICED_SQL (delisted_at IS NULL AND hidden_at IS NULL AND
-- price IS NOT NULL) that 0012 uses: the beds-bucket call sites disagree on
-- delisted_at and price. trends scans full history (no delisted_at filter,
-- and inventory's beds-mix count doesn't require price), while negotiation
-- scans ONLY delisted rows. hidden_at IS NULL is the one predicate every site
-- shares, so it's the widest condition still valid for all of them --
-- delisted_at/price stay as ordinary residual filters on the narrowed set.
CREATE INDEX IF NOT EXISTS listings_hood_beds_bucket
  ON listings (neighborhood_id, LEAST(beds, 5), price)
  WHERE hidden_at IS NULL;

-- Citywide companion: the neighborhood_id-leading index above can't be
-- seeked when hood is unfiltered (market's citywide rollup; budget/
-- inventory/negotiation's "All neighborhoods" view), since there's no
-- leading-column value to seek on. Dropping neighborhood_id from the lead
-- keeps citywide-by-beds queries on an index seek too.
CREATE INDEX IF NOT EXISTS listings_beds_bucket
  ON listings (LEAST(beds, 5), price)
  WHERE hidden_at IS NULL;
