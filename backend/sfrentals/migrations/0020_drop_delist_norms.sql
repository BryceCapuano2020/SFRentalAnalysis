-- Drop mv_delist_norms: its only consumer was the per-listing negotiation
-- leverage market_time signal, removed in this commit. The unique index
-- (mv_delist_norms_key) drops with the view.
DROP MATERIALIZED VIEW IF EXISTS mv_delist_norms;
