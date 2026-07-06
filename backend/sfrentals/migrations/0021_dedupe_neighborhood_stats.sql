-- mv_neighborhood_stats double-counted reposted units: a unit reposted while
-- still active (delisted_at IS NULL on both the original and the repost row)
-- contributed 2+ rows to median_rent/median_ppsf/inventory for one physical
-- unit. Redefine over the same one-row-per-repost-group collapse the scam
-- gate already uses for its comp median (sfrentals.comps.dedupe_units_sql,
-- over ACTIVE_PRICED_SQL) so the Dashboard headline agrees with the deduped
-- basis a listing's "vs market" is judged against. DROP+CREATE (matviews
-- can't ALTER their query) keeps the unique index CONCURRENTLY needs.
DROP MATERIALIZED VIEW IF EXISTS mv_neighborhood_stats;
CREATE MATERIALIZED VIEW mv_neighborhood_stats AS
WITH deduped AS (
  SELECT COALESCE(repost_group_id::text, cl_post_id::text) AS comp_key,
         neighborhood_id,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY price) AS price,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY sqft)
           FILTER (WHERE sqft > 0) AS sqft
  FROM listings
  WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL
  GROUP BY comp_key, neighborhood_id, beds
)
SELECT neighborhood_id,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median_rent,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price::numeric
         / NULLIF(sqft, 0)) FILTER (WHERE sqft > 0) AS median_ppsf,
       count(*) AS inventory
FROM deduped
GROUP BY neighborhood_id;
CREATE UNIQUE INDEX mv_neighborhood_stats_key
  ON mv_neighborhood_stats (neighborhood_id);
