-- D1 fix: a served listing (hidden_at IS NULL) could carry a live stage='llm'
-- scam verdict in rejected_listings, so a rejected row and a served row
-- coexisted for the same post -- served on list/detail/geo despite being
-- scam-flagged, and double-counted (both "rejected" and "accepted") in
-- scam_rate/gate_accuracy. Root cause: the pre-advisory-lock, dual-scraper
-- era let two concurrent cycles gate the same brand-new post differently
-- (one persisting it as a listing, the other writing the reject row) before
-- either write was visible to the other. That race is closed at the source:
-- pipeline.run_cycle now serializes cycles end-to-end behind a
-- pg_try_advisory_lock, and pipeline._gather's new_items filter already
-- excludes any cl_post_id present in EITHER listings or rejected_listings, so
-- an accepted listing can never receive a later llm/rule reject row and vice
-- versa. This is a one-time cleanup of the historical leak, not a recurring
-- condition -- see queries.NOT_HIDDEN_SQL for the belt-and-suspenders read
-- guard.
UPDATE listings SET hidden_at = now(), hidden_reason = 'conflicting_llm_reject'
WHERE hidden_at IS NULL
  AND EXISTS (
    SELECT 1 FROM rejected_listings r
    WHERE r.cl_post_id = listings.cl_post_id AND r.stage = 'llm'
  );
