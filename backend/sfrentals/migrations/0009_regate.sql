-- Per-cycle LLM re-review timestamp for the below-market suspect band (DESIGN §5
-- second-look sweep). The ingest gate judges each listing once, against the comps
-- that existed that day; comps mature, CL flags land, dup clusters grow — but an
-- accepted listing is otherwise never re-judged. This stamps every LLM re-review
-- so a clean verdict holds for REGATE_REVIEW_TTL (7d, sweep.py) instead of asking
-- the model the same question every 2h cycle. Fail-open (needs_review) verdicts
-- stamp it too, so an LLM outage can't requeue the same rows forever — they
-- re-enter naturally after the TTL. NULL = never reviewed. Idempotent.
ALTER TABLE listings ADD COLUMN IF NOT EXISTS llm_regated_at timestamptz;

-- Both the "reviewed recently?" skip and the oldest-first backlog drain key on
-- this column, so index it (NULLs first = never-reviewed, the priority tail).
CREATE INDEX IF NOT EXISTS listings_llm_regated ON listings (llm_regated_at);
