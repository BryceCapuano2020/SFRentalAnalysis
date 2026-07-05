-- Delist-velocity norms (A2). Per neighborhood x beds median days-to-delist over
-- listings delisted in the trailing 90 days, plus SF-wide per-beds fallback rows
-- (neighborhood_id NULL) for thin buckets. Fed a per-listing market-time signal,
-- removed in 0020. Uses the same group-aware market start as the listings query
-- (min(posted_at, first_seen) across a repost group). REFRESH ... CONCURRENTLY
-- post-cycle; requires the unique index below.
CREATE MATERIALIZED VIEW mv_delist_norms AS
WITH g AS (
  SELECT repost_group_id, min(LEAST(posted_at, first_seen)) AS group_start
  FROM listings WHERE repost_group_id IS NOT NULL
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

-- COALESCE keys the lone citywide (NULL neighborhood) row per beds so the unique
-- index REFRESH ... CONCURRENTLY requires treats it as a single distinct row.
CREATE UNIQUE INDEX mv_delist_norms_key
  ON mv_delist_norms (COALESCE(neighborhood_id, -1), beds);
