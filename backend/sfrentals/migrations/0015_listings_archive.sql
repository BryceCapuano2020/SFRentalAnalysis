-- Archive tables for the data-retention job (sfrentals/maintenance.py; REVIEW.md
-- P2). Listings delisted longer than the retention window are MOVED here out of
-- listings/price_history to keep the hot tables lean — never hard-deleted, since
-- a listing's detail page is the surviving record once it's gone from CL.
--
-- `LIKE src INCLUDING DEFAULTS` mirrors column names/types/not-null/defaults
-- only — no PK/FK/indexes, which archived rows don't need (no cascading writes,
-- no hot-path lookups). Two side effects worth naming, both harmless here:
--   * listings.geom is GENERATED; without INCLUDING GENERATED the mirrored
--     column is an ordinary geometry column, so the archive job's plain
--     `INSERT ... SELECT *` can write the already-computed value into it.
--   * price_history.id's `nextval(...)` default is copied verbatim, sharing the
--     source sequence — inert since the archive job always carries over the
--     concrete id rather than defaulting it.
CREATE TABLE IF NOT EXISTS listings_archive (LIKE listings INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS price_history_archive (LIKE price_history INCLUDING DEFAULTS);
