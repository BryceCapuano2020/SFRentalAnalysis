-- Gate-accuracy instrumentation (§6 persistence tradeoff): a hidden-listing
-- recheck pass re-fetches a hidden-but-still-live row's CL page periodically to
-- see whether CL itself later confirmed the hide (flagged), the listing
-- delisted organically (expired/deleted/gone_404 — also consistent with a
-- correct hide), or it's still just sitting there live (no verdict yet).
-- Feeds M2 (wrongful-hide rate). NULL = never rechecked. Never touches
-- delisted_at — the row is still live; unhiding is a separate, later concern.
ALTER TABLE listings ADD COLUMN IF NOT EXISTS hidden_rechecked_at timestamptz;
ALTER TABLE listings ADD COLUMN IF NOT EXISTS hidden_recheck_outcome text;

-- listings_archive was snapshotted `LIKE listings` at migration 0015 and never
-- re-syncs (maintenance.archive_old_delisted's `INSERT ... SELECT *` requires
-- an exact column match) -- every listings column added after 0015 must mirror
-- here too.
ALTER TABLE listings_archive ADD COLUMN IF NOT EXISTS hidden_rechecked_at timestamptz;
ALTER TABLE listings_archive ADD COLUMN IF NOT EXISTS hidden_recheck_outcome text;

-- Partial index for the recheck-candidate scan (hidden, still-live rows).
CREATE INDEX IF NOT EXISTS listings_hidden_recheck
  ON listings (hidden_at)
  WHERE hidden_at IS NOT NULL AND delisted_at IS NULL;

-- Per-cycle counters for the two gate-accuracy passes (cl_flagged retro-hides
-- from the existing delist-reason pass; hidden-recheck outcomes from the new
-- pass above). Idempotent.
ALTER TABLE scrape_runs ADD COLUMN IF NOT EXISTS cl_flagged_count integer NOT NULL DEFAULT 0;
ALTER TABLE scrape_runs ADD COLUMN IF NOT EXISTS hidden_rechecked_count integer NOT NULL DEFAULT 0;
