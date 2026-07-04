-- Fail-open observability (architecture review). The scam gate's stage-2 LLM
-- fail-opens to PASS (reason 'needs_review_failopen') on any CLI/API failure, so
-- a broken claude binary silently admits every ambiguous listing while the run
-- still reads 'ok'. Count fail-opens per run so a blind gate surfaces as a
-- 'degraded' run (a new scrape_runs.status value; the column is free text, no
-- CHECK constraint to widen) instead of staying green. Idempotent.
ALTER TABLE scrape_runs ADD COLUMN IF NOT EXISTS llm_failopen integer NOT NULL DEFAULT 0;
