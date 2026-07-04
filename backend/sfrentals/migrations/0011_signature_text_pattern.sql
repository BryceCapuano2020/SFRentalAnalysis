-- listings_signature btree can't serve its own prefix-LIKE lookups (REVIEW.md
-- #30). match_repost_group and repost_group_size (persist.py) both filter
-- `signature LIKE 'geohash:%'`; under the default (non-C) locale a plain
-- btree can't index-scan a prefix LIKE, so every lookup falls back to a full
-- scan. Rebuild the index with text_pattern_ops, which orders by raw byte
-- value and supports prefix LIKE regardless of locale. Idempotent.
DROP INDEX IF EXISTS listings_signature;
CREATE INDEX listings_signature ON listings (signature text_pattern_ops);
