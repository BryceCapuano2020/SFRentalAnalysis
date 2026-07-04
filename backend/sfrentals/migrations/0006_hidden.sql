-- Reversible soft-hide for scam-suspect listings (retro re-gate). hidden_at is
-- orthogonal to delisted_at: a hidden row keeps its true liveness but vanishes
-- from every renter/stat surface. Replaces regate's old delisted_at fakery, so
-- retro-hidden scams no longer masquerade as organic delistings in /gone and the
-- delist-norm stats. Idempotent throughout.
ALTER TABLE listings ADD COLUMN IF NOT EXISTS hidden_at    timestamptz;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS hidden_reason text;

-- Partial index for the hot "visible" predicate (hidden_at IS NULL on nearly
-- every read); keyed by the active-liveness column it pairs with.
CREATE INDEX IF NOT EXISTS listings_visible
  ON listings (delisted_at) WHERE hidden_at IS NULL;

-- 'retro' = post-ingest hide (persist.hide_listings), distinct from the ingest
-- 'rule'/'llm' stages. DROP-then-ADD keeps the CHECK widening re-runnable.
ALTER TABLE rejected_listings DROP CONSTRAINT IF EXISTS rejected_listings_stage_check;
ALTER TABLE rejected_listings ADD  CONSTRAINT rejected_listings_stage_check
  CHECK (stage IN ('rule', 'llm', 'retro'));

-- Matviews read base listings, so recreate them with the visibility predicate.
-- DROP ... IF EXISTS + recreate is idempotent; left unpopulated until the next
-- REFRESH (persist.refresh_matviews), matching first-deploy behavior.

DROP MATERIALIZED VIEW IF EXISTS mv_price_trends;
CREATE MATERIALIZED VIEW mv_price_trends AS
SELECT neighborhood_id, beds, date_trunc('day', first_seen) AS day,
       percentile_cont(0.25) WITHIN GROUP (ORDER BY price) AS p25,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median,
       percentile_cont(0.75) WITHIN GROUP (ORDER BY price) AS p75,
       count(*) AS n
FROM listings WHERE price IS NOT NULL AND hidden_at IS NULL
GROUP BY 1, 2, 3;
CREATE UNIQUE INDEX mv_price_trends_key
  ON mv_price_trends (neighborhood_id, beds, day);

DROP MATERIALIZED VIEW IF EXISTS mv_neighborhood_stats;
CREATE MATERIALIZED VIEW mv_neighborhood_stats AS
SELECT neighborhood_id,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median_rent,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price::numeric
         / NULLIF(sqft, 0)) FILTER (WHERE sqft > 0) AS median_ppsf,
       count(*) AS inventory
FROM listings
WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL
GROUP BY 1;
CREATE UNIQUE INDEX mv_neighborhood_stats_key
  ON mv_neighborhood_stats (neighborhood_id);

DROP MATERIALIZED VIEW IF EXISTS mv_delist_norms;
CREATE MATERIALIZED VIEW mv_delist_norms AS
WITH g AS (
  SELECT repost_group_id, min(LEAST(posted_at, first_seen)) AS group_start
  FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL
  GROUP BY repost_group_id
),
d AS (
  SELECT l.neighborhood_id, l.beds,
         extract(epoch from (l.delisted_at
           - COALESCE(g.group_start, LEAST(l.posted_at, l.first_seen)))) / 86400.0
           AS days_to_delist
  FROM listings l
  LEFT JOIN g ON g.repost_group_id = l.repost_group_id
  WHERE l.delisted_at IS NOT NULL
    AND l.hidden_at IS NULL
    AND l.delisted_at >= now() - interval '90 days'
    AND l.beds IS NOT NULL
)
SELECT neighborhood_id, beds,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY days_to_delist) AS median_days,
       count(*) AS n
FROM d
WHERE neighborhood_id IS NOT NULL
GROUP BY neighborhood_id, beds
UNION ALL
SELECT NULL::int AS neighborhood_id, beds,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY days_to_delist) AS median_days,
       count(*) AS n
FROM d
GROUP BY beds;
CREATE UNIQUE INDEX mv_delist_norms_key
  ON mv_delist_norms (COALESCE(neighborhood_id, -1), beds);
