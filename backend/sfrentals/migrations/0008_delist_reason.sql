-- Craigslist's own removal verdict, captured when a listing delists. 'flagged'
-- (community-flagged) is ground-truth scam confirmation and feeds the retro-hide;
-- 'expired'/'deleted'/'gone_404' are innocent lifecycle outcomes recorded for
-- context. NULL until a delist is classified, or while a recheck is deferred past
-- the per-cycle politeness cap (backfilled a later cycle). Idempotent.
ALTER TABLE listings ADD COLUMN IF NOT EXISTS delist_reason text;
