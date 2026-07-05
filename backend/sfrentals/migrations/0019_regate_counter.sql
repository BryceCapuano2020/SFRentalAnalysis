-- rejected_rule previously conflated ingest-time rule rejects with sweep
-- regate-hides (pipeline.py summed res.rejected_rule + res.rejected_regate
-- before persisting), making per-run debugging misleading. Split the sweep
-- side into its own counter, mirroring cl_flagged_count/hidden_rechecked_count
-- (0016) and exonerated_count (0018). Idempotent.
ALTER TABLE scrape_runs ADD COLUMN IF NOT EXISTS rejected_regate integer NOT NULL DEFAULT 0;
