-- Data-integrity CHECKs (review P2) + per-table autovacuum tuning.
--
-- price/beds are legitimately NULL (unpriced listing / beds not parsed), but
-- never <= 0 for a real row: the scam gate's hard price floor (rules.py
-- GATE_PRICE_MIN=1000) rejects anything below it before persist, and beds is
-- parsed as a non-negative count (0 = studio). Added directly (not NOT VALID +
-- VALIDATE): migrate.py runs a migration file as one implicit transaction, so
-- NOT VALID's online-lock benefit doesn't apply here, and no persisted row can
-- violate these given the gate above.
ALTER TABLE listings ADD CONSTRAINT listings_price_positive CHECK (price IS NULL OR price > 0);
ALTER TABLE listings ADD CONSTRAINT listings_beds_nonneg CHECK (beds IS NULL OR beds >= 0);

-- listings/price_history churn every scrape cycle (delist/repost + new price
-- rows); the 20%-dead-tuples default lets bloat build up between autovacuums
-- as they grow, so vacuum 4x more often on these two.
ALTER TABLE listings SET (autovacuum_vacuum_scale_factor = 0.05);
ALTER TABLE price_history SET (autovacuum_vacuum_scale_factor = 0.05);
