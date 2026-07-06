-- Least-privilege DB roles, splitting today's single superuser (`sfrentals`)
-- into three: sfr_api (SELECT-only), sfr_writer (scrape writes + matview
-- refresh), sfr_migrate (DDL owner). A compromised public API or scraper can
-- then never write schema or, for the API, write data at all.
--
--   sfr_api     SELECT-only -- the read-only FastAPI's entire read surface.
--   sfr_writer  INSERT/UPDATE/DELETE on scrape-written tables + matview
--               refresh (REFRESH MATERIALIZED VIEW requires ownership, not
--               just a grant -- see the matview section below).
--   sfr_migrate DDL owner: base tables, sequences, schema_migrations.
--
-- Precondition: run this AFTER `python -m sfrentals.runner migrate` (as the
-- superuser) has created the schema at least once, so the objects granted
-- below already exist. Re-running this script (e.g. after a schema change)
-- is safe -- every statement is idempotent.
--
-- Apply (superuser), with dev-default passwords (fine on localhost only):
--   psql "$SUPERUSER_DSN" -d sfrentals -f deploy/db/roles.sql
-- Apply with real passwords (required for any non-local deployment):
--   psql "$SUPERUSER_DSN" -d sfrentals \
--     -v api_pw="$SFR_API_PASSWORD" \
--     -v writer_pw="$SFR_WRITER_PASSWORD" \
--     -v migrate_pw="$SFR_MIGRATE_PASSWORD" \
--     -f deploy/db/roles.sql
-- Local compose db:
--   docker compose exec -T db psql -U sfrentals -d sfrentals -f - < deploy/db/roles.sql
-- Then point each component's DATABASE_URL_* (backend/sfrentals/config.py) at
-- the matching role: api -> DATABASE_URL_API (sfr_api), the scraper's
-- `serve`/`once` cycle -> DATABASE_URL_WRITER (sfr_writer), and `runner
-- migrate` -> DATABASE_URL_MIGRATE (sfr_migrate). Each falls back to
-- DATABASE_URL when unset, so a single-DSN dev/test setup is unaffected.
--
-- Object names verified against backend/sfrentals/migrations/*.sql (schema
-- currently at 0023) and every INSERT/UPDATE/DELETE in persist/*.py,
-- scraper/pipeline.py, maintenance.py, geo/neighborhoods.py.

\if :{?api_pw}
\else
\set api_pw 'sfr_api_dev'
\endif
\if :{?writer_pw}
\else
\set writer_pw 'sfr_writer_dev'
\endif
\if :{?migrate_pw}
\else
\set migrate_pw 'sfr_migrate_dev'
\endif

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sfr_api') THEN
    CREATE ROLE sfr_api LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sfr_writer') THEN
    CREATE ROLE sfr_writer LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sfr_migrate') THEN
    CREATE ROLE sfr_migrate LOGIN;
  END IF;
END $$;

-- Passwords: re-set on every run (cheap, idempotent) so rotating a secret is
-- just re-running this script with a new -v value.
ALTER ROLE sfr_api     WITH LOGIN PASSWORD :'api_pw';
ALTER ROLE sfr_writer  WITH LOGIN PASSWORD :'writer_pw';
ALTER ROLE sfr_migrate WITH LOGIN PASSWORD :'migrate_pw';

-- Baseline connect/usage. Adjust the database name if not using compose's
-- default ('sfrentals').
GRANT CONNECT ON DATABASE sfrentals TO sfr_api, sfr_writer, sfr_migrate;
GRANT USAGE ON SCHEMA public TO sfr_api, sfr_writer, sfr_migrate;
GRANT CREATE ON SCHEMA public TO sfr_migrate;  -- new tables/matviews/indexes

-- --- sfr_migrate: DDL owner ------------------------------------------------
-- Owning the base tables gives sfr_migrate ALTER/DROP/CREATE INDEX rights
-- without superuser (matches every existing migration's ALTER TABLE / CREATE
-- INDEX / DROP CONSTRAINT pattern). schema_migrations is migrate.py's own
-- bookkeeping table -- migrate-owned, not readable by api/writer.
ALTER TABLE neighborhoods         OWNER TO sfr_migrate;
ALTER TABLE listings              OWNER TO sfr_migrate;
ALTER TABLE price_history         OWNER TO sfr_migrate;
ALTER TABLE rejected_listings     OWNER TO sfr_migrate;
ALTER TABLE scrape_runs           OWNER TO sfr_migrate;
ALTER TABLE listings_archive      OWNER TO sfr_migrate;  -- 0015: retention archive
ALTER TABLE price_history_archive OWNER TO sfr_migrate;
ALTER TABLE schema_migrations     OWNER TO sfr_migrate;

-- Serial PK sequences (neighborhoods.id, price_history.id, scrape_runs.id)
-- follow their table's DDL ownership; nextval() access for writer-inserted
-- tables is granted separately below. listings/rejected_listings have no
-- sequence (bigint PK supplied by the scraper, not serial); the archive
-- tables' `id` default reuses price_history_id_seq (0015: `LIKE ... INCLUDING
-- DEFAULTS`), so no separate sequence exists for them either.
ALTER SEQUENCE neighborhoods_id_seq  OWNER TO sfr_migrate;
ALTER SEQUENCE price_history_id_seq  OWNER TO sfr_migrate;
ALTER SEQUENCE scrape_runs_id_seq    OWNER TO sfr_migrate;

-- Note for future migrations: CREATE EXTENSION postgis (0001_init.sql) needs
-- superuser (or a trusted-extension build) even for sfr_migrate; a brand-new
-- extension is a one-off superuser bootstrap step, not routine DDL.

-- --- Materialized views: owned by sfr_writer, not sfr_migrate --------------
-- REFRESH MATERIALIZED VIEW has no grantable ACL privilege pre-PG17 (the
-- MAINTAIN privilege lands in PG17; this stack pins postgis/postgis:16) --
-- only the owner (or superuser) may refresh. persist/matviews.py's refresh
-- loop runs unmodified once sfr_writer owns these, so ownership beats a
-- superuser workaround. sfr_migrate still needs to DROP/CREATE them across
-- schema changes (0006_hidden.sql, 0021_dedupe_neighborhood_stats.sql,
-- 0023_pacific_day_buckets.sql all did exactly this) -- solved by granting
-- sfr_migrate membership in sfr_writer just below, which lets it act as owner
-- (DROP/CREATE) without sfr_writer gaining any DDL rights back. mv_delist_norms
-- (0004) was DROPped in migration 0020, and mv_price_trends (0002) was DROPped
-- in migration 0026 -- neither exists anymore, so neither is listed here.
--
-- IMPORTANT for future migrations: any migration that DROPs+CREATEs one of
-- these matviews resets its owner to whoever runs the migration
-- (sfr_migrate) -- CREATE MATERIALIZED VIEW always sets owner = current
-- user, membership doesn't carry through DDL the way it does for DML. The
-- migration CANNOT fix this itself with `ALTER ... OWNER TO sfr_writer;`:
-- that statement requires the NEW owner to hold CREATE on the schema
-- (Postgres's ownership-reassignment check), and sfr_writer deliberately has
-- none -- so it fails under the real migration path (DATABASE_URL_MIGRATE /
-- sfr_migrate, non-superuser) with "permission denied for schema public" even
-- though sfr_migrate is a member of sfr_writer. This script MUST be
-- re-applied (as superuser) after any such migration, before the next
-- refresh.
--
-- This is no longer a purely silent trap: `runner migrate` (backend/sfrentals/
-- runner.py::_handle_matview_ownership) greps its own just-applied migrations
-- for "MATERIALIZED VIEW" and, on a hit, either auto-runs the two statements
-- below (if DATABASE_URL_SUPERUSER is set -- opt-in, unset by default, not
-- wired into any compose file) or logs a loud warning naming the exact
-- migration and the psql command below. Either way, re-running this whole
-- script as superuser remains correct and safe (idempotent).
ALTER MATERIALIZED VIEW mv_neighborhood_stats OWNER TO sfr_writer;
GRANT sfr_writer TO sfr_migrate;

-- --- sfr_api: SELECT-only, the API's read surface ---------------------------
-- Matches every FROM/JOIN in backend/sfrentals/api/queries.py + routes/meta.py.
-- listings_archive/price_history_archive are retention cold storage, not read
-- by the API -- no grant.
GRANT SELECT ON
  neighborhoods, listings, price_history, rejected_listings, scrape_runs,
  mv_neighborhood_stats
TO sfr_api;

-- --- sfr_writer: scrape-cycle writes + matview refresh ----------------------
-- SELECT is needed too: pipeline.py/persist.py read back listings/rejected
-- state for diffing, repost-group chaining, and idempotency checks.
GRANT SELECT ON neighborhoods TO sfr_writer;                          -- resolve() only
GRANT SELECT, INSERT, UPDATE, DELETE ON listings TO sfr_writer;
-- DELETE: maintenance.archive_old_delisted (retention) and
-- maintenance.purge_expired_quarantine (DESIGN §6 TTL purge, run every
-- scrape cycle via scraper/pipeline.py) both hard-delete rows.
GRANT SELECT, INSERT, DELETE ON price_history TO sfr_writer;
GRANT SELECT, INSERT, DELETE ON rejected_listings TO sfr_writer;
-- DELETE: persist/lifecycle.py's exonerate() removes the 'retro' ledger row
-- once a wrongful hide is reversed (DESIGN §6).
GRANT SELECT, INSERT, UPDATE ON scrape_runs TO sfr_writer;
GRANT INSERT ON listings_archive, price_history_archive TO sfr_writer; -- maintenance.py retention job
GRANT USAGE, SELECT ON SEQUENCE price_history_id_seq, scrape_runs_id_seq
  TO sfr_writer;
-- No neighborhoods INSERT/UPDATE: seeding (geo/neighborhoods.seed) runs inside
-- runner.py's bootstrap_schema() under sfr_migrate (DATABASE_URL_MIGRATE),
-- alongside migrate -- treated as migrate-owned reference-data maintenance,
-- not routine scrape traffic.
-- Matview REFRESH needs no explicit grant here: sfr_writer owns them (above).

-- --- Default privileges for future migrations -------------------------------
-- Applies automatically to new tables/sequences sfr_migrate creates (Postgres
-- buckets materialized views under "TABLES" for this purpose too). Baseline
-- assumes new tables follow the existing pattern (api-readable, scraper-
-- written incl. delete); REVOKE explicitly in the migration if a future table
-- shouldn't be.
ALTER DEFAULT PRIVILEGES FOR ROLE sfr_migrate IN SCHEMA public
  GRANT SELECT ON TABLES TO sfr_api;
ALTER DEFAULT PRIVILEGES FOR ROLE sfr_migrate IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO sfr_writer;
ALTER DEFAULT PRIVILEGES FOR ROLE sfr_migrate IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO sfr_writer;
