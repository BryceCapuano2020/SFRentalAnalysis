-- mv_price_trends (0002_matviews.sql) has never had an API caller --
-- queries.py's trends() computes week-over-week/velocity straight from
-- listings, per DESIGN §7's note that it's queryable without a matview at
-- current volume. It was refreshed every scrape cycle for no reader. Drop it;
-- CASCADE takes its mv_price_trends_key index with it.
DROP MATERIALIZED VIEW IF EXISTS mv_price_trends CASCADE;
