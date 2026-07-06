-- Finding D2: 24% of repost groups blend two different physical units,
-- discovered as members disagreeing on beds within one repost_group_id (e.g.
-- nine 1BRs mixed with thirteen 2BRs). Root cause was repost.plausible_relist
-- only blocking a beds mismatch when BOTH sides were known -- a NULL-beds
-- relisting bridged an existing group to a different-beds unit's group. That
-- matcher gap is fixed (repost.py); this is the one-off backfill splitting
-- already-drifted groups so members with different beds no longer share a
-- repost_group_id.
--
-- Per repost_group_id, partition members by raw beds (NULL is its own
-- partition, matching the query-side IS NOT DISTINCT FROM scoping in
-- sfrentals/api/queries.py's _GROUP_JOIN). The largest partition keeps the
-- original id (minimizes churn to existing repost_count/group_first_seen
-- history); every other multi-member partition mints a fresh id; a partition
-- left with exactly one member is ungrouped (repost_group_id = NULL) --
-- a lone row is no longer a "repost group" of anything once split out.
--
-- Idempotent: once every repost_group_id has a single beds partition (true
-- immediately after this runs), n_partitions = 1 for all groups and the
-- final UPDATE matches zero rows on any rerun.
WITH partitions AS (
  SELECT repost_group_id, beds, count(*) AS n,
         gen_random_uuid() AS candidate_gid
  FROM listings
  WHERE repost_group_id IS NOT NULL
  GROUP BY repost_group_id, beds
),
ranked AS (
  SELECT p.*,
         count(*) OVER (PARTITION BY repost_group_id) AS n_partitions,
         row_number() OVER (
           PARTITION BY repost_group_id
           ORDER BY n DESC, beds NULLS LAST
         ) AS partition_rank
  FROM partitions p
),
reassign AS (
  SELECT repost_group_id AS old_gid, beds,
         CASE
           WHEN n_partitions = 1 THEN repost_group_id    -- no drift, unchanged
           WHEN partition_rank = 1 THEN repost_group_id  -- largest partition keeps the id
           WHEN n >= 2 THEN candidate_gid                -- split-off, still >=2 members
           ELSE NULL                                     -- lone drifted member, ungroup
         END AS new_gid
  FROM ranked
)
UPDATE listings l
SET repost_group_id = r.new_gid
FROM reassign r
WHERE l.repost_group_id = r.old_gid
  AND l.beds IS NOT DISTINCT FROM r.beds
  AND l.repost_group_id IS DISTINCT FROM r.new_gid;
