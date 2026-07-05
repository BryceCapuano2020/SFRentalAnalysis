-- Auto-exoneration (DESIGN §6): reason-aware self-heal for wrongly hidden
-- listings. `exonerated_at` is a permanent flap guard -- once set it is never
-- cleared (not even by a later re-hide), so a row is auto-exonerated at most
-- once ever. NULL = never exonerated.
ALTER TABLE listings ADD COLUMN IF NOT EXISTS exonerated_at timestamptz;

-- listings_archive mirrors every listings column added since 0015 (0016's
-- comment): archive.py's `INSERT ... SELECT *` needs an exact column match.
ALTER TABLE listings_archive ADD COLUMN IF NOT EXISTS exonerated_at timestamptz;

-- Per-cycle counter, mirroring cl_flagged_count/hidden_rechecked_count (0016)
-- and image_hash_missing_count (0017). Idempotent.
ALTER TABLE scrape_runs ADD COLUMN IF NOT EXISTS exonerated_count integer NOT NULL DEFAULT 0;
