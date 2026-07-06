-- Schema-level synthetic marker. Until now the ONLY thing distinguishing
-- seed_demo's synthetic rows from real scraped data was an informal
-- convention (cl_post_id >= 9_000_000_000 + a "[demo]" title prefix) -- a
-- single `--force` flag away from permanently mixing synthetic rows into a
-- real/prod dataset, with no reliable way to identify or purge them.
--
-- `is_synthetic` becomes the source of truth; the cl_post_id/title
-- conventions stay as belt-and-suspenders but are no longer load-bearing.
-- DEFAULT false means every existing (real or pre-existing demo-by-
-- convention) row is correctly `false` -- this column only starts meaning
-- something for rows inserted going forward via the hardened seed_demo.
--
-- All four tables seed_demo.py populates get the column, not just listings:
-- price_history and rejected_listings/scrape_runs rows aren't derivable from
-- listings.is_synthetic alone (rejected_listings/scrape_runs have no FK back
-- to listings at all), so a clean synthetic-only purge needs each table
-- self-tagged.
ALTER TABLE listings          ADD COLUMN IF NOT EXISTS is_synthetic boolean NOT NULL DEFAULT false;
ALTER TABLE price_history     ADD COLUMN IF NOT EXISTS is_synthetic boolean NOT NULL DEFAULT false;
ALTER TABLE rejected_listings ADD COLUMN IF NOT EXISTS is_synthetic boolean NOT NULL DEFAULT false;
ALTER TABLE scrape_runs       ADD COLUMN IF NOT EXISTS is_synthetic boolean NOT NULL DEFAULT false;

-- listings_archive/price_history_archive mirror every listings/price_history
-- column added since 0015 (see 0016/0018's comment) -- maintenance.py's
-- archive_old_delisted does a plain `INSERT ... SELECT *`, which needs an
-- exact column match with the source table.
ALTER TABLE listings_archive      ADD COLUMN IF NOT EXISTS is_synthetic boolean NOT NULL DEFAULT false;
ALTER TABLE price_history_archive ADD COLUMN IF NOT EXISTS is_synthetic boolean NOT NULL DEFAULT false;

-- Guard queries (seed_demo's real-vs-synthetic check) filter listings by this
-- column; index it for a cheap count even as the table grows.
CREATE INDEX IF NOT EXISTS listings_is_synthetic ON listings (is_synthetic);
