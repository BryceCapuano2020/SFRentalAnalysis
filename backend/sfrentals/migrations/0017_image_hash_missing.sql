-- Image-hash-missing observability (metadata-integrity review). A rule-PASS
-- claiming photos (image_count > 0) but with zero captured image dhashes means
-- the image-dup signal was blind for that row -- persist.build_scam_context now
-- demotes it to ambiguous ('image_hash_missing') instead of trusting "has
-- photos". Count occurrences per run, mirroring llm_failopen (0010), so a
-- cycle where every image fetch failed doesn't stay silently 'ok'. Idempotent.
ALTER TABLE scrape_runs ADD COLUMN IF NOT EXISTS image_hash_missing_count integer NOT NULL DEFAULT 0;
