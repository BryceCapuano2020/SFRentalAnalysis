-- Parser-drift observability (review #26). A renamed selector (e.g. the price
-- field) can NULL a value on every parsed listing while the cycle otherwise
-- completes normally -- the run still reports 'ok', silently corrupting new
-- rows. Record each tracked field's NULL fraction over this cycle's freshly
-- parsed listings so a selector rename shows up as a rate jump, not silence.
ALTER TABLE scrape_runs ADD COLUMN IF NOT EXISTS null_rates jsonb;
