-- Reclassify existing ingest-time below-market rejects to match their
-- sweep-time twin (regate.regate_below_market): pipeline.py now hides them
-- 'below_market_scam' (unprefixed), same as the sweep pass, instead of
-- 'quarantine:below_market_scam' -- the quarantine path made them invisible
-- to gate_accuracy's M2 metric and permanently unrecoverable past
-- quarantine_ttl_days (maintenance.purge_expired_quarantine), unlike every
-- other rule-stage reject that class is meant for. Backfill any rows a prior
-- cycle already quarantined under the old reason so they become exoneration-
-- eligible and M2-counted immediately, without waiting on new ingests.
-- Idempotent: the WHERE guard makes reruns no-ops.
UPDATE listings SET hidden_reason = 'below_market_scam'
WHERE hidden_reason = 'quarantine:below_market_scam';
