-- Bucket mv_price_trends' `day` in Pacific time (api/queries.py's APP_TZ /
-- _day_bucket): first_seen is timestamptz and the db sets no session TZ
-- (defaults to UTC), so date_trunc('day', first_seen) grouped by UTC calendar
-- day -- SF evening listings (~4pm-midnight Pacific) landed in the NEXT UTC
-- day, shifting the price-trend chart up to ~8h from what a Bay Area renter
-- calls "today". `AT TIME ZONE` on a timestamptz converts to local wall-clock
-- before truncating; a named zone (not a fixed offset) keeps it DST-aware.
-- SQL can't import the Python constant, so this literal must be kept in sync
-- with queries.APP_TZ by hand.
--
-- mv_neighborhood_stats is an active-listings snapshot with no time bucket
-- (see 0021) -- untouched here, nothing to shift.
--
-- DROP+CREATE (matviews can't ALTER their query) keeps the unique index
-- CONCURRENTLY needs.
DROP MATERIALIZED VIEW IF EXISTS mv_price_trends;
CREATE MATERIALIZED VIEW mv_price_trends AS
SELECT neighborhood_id, beds,
       date_trunc('day', first_seen AT TIME ZONE 'America/Los_Angeles') AS day,
       percentile_cont(0.25) WITHIN GROUP (ORDER BY price) AS p25,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median,
       percentile_cont(0.75) WITHIN GROUP (ORDER BY price) AS p75,
       count(*) AS n
FROM listings WHERE price IS NOT NULL AND hidden_at IS NULL
GROUP BY 1, 2, 3;
CREATE UNIQUE INDEX mv_price_trends_key
  ON mv_price_trends (neighborhood_id, beds, day);

-- DROP+CREATE resets owner to whoever runs this migration (sfr_migrate), same
-- as 0006/0021. NOT fixed here with `ALTER ... OWNER TO sfr_writer`: Postgres
-- requires the NEW owner to hold CREATE on the containing schema for that
-- statement to succeed (ATExecChangeOwner's namespace ACL check), and
-- sfr_writer deliberately has no CREATE on public (deploy/db/roles.sql's
-- least-privilege split) -- so run as sfr_migrate (the real migration path,
-- DATABASE_URL_MIGRATE) it fails with "permission denied for schema public"
-- even though sfr_migrate is a member of sfr_writer. Re-apply
-- deploy/db/roles.sql (as superuser) after this migration to restore
-- sfr_writer ownership before the next refresh, exactly as 0021 requires.
