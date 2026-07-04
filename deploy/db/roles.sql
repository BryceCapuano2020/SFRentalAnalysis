-- PROVISIONING-GATED — apply manually during VPS setup, not auto-run.
-- Not referenced by migrate.py, compose, or any LaunchAgent; stays a manual
-- runbook step. Splits today's single superuser DB role (REVIEW.md #6) into
-- three least-privilege roles:
--
--   sfr_api     SELECT-only, the read-only FastAPI's entire read surface.
--   sfr_writer  INSERT/UPDATE on scrape-written tables + matview refresh.
--   sfr_migrate DDL owner: base tables, sequences, schema_migrations.
--
-- Precondition: run this AFTER `python -m sfrentals.runner migrate` has
-- created the schema at least once (so the objects below already exist).
-- Object names verified against backend/sfrentals/migrations/*.sql (see
-- 0001_init.sql, 0002_matviews.sql, 0006_hidden.sql) and migrate.py.
--
-- Apply:  psql "$SUPERUSER_DSN" -d sfrentals -f deploy/db/roles.sql
-- Then set passwords out-of-band (never commit them):
--   ALTER ROLE sfr_api     WITH PASSWORD '<from secret manager>';
--   ALTER ROLE sfr_writer  WITH PASSWORD '<from secret manager>';
--   ALTER ROLE sfr_migrate WITH PASSWORD '<from secret manager>';
-- Then point each component's DATABASE_URL at the matching role: api ->
-- sfr_api, the scraper's `serve`/`once` DSN -> sfr_writer, and the one-off
-- `runner migrate` invocation -> sfr_migrate.
--
-- Caveat (code follow-up, not solved by this file): runner.py's bootstrap()
-- -- migrate.run() + neighborhoods.seed() -- currently runs on EVERY
-- invocation (`serve`/`once` included), not just `migrate`. Pointing the
-- continuous scraper DSN at sfr_writer will break that bootstrap() call
-- (no DDL/schema_migrations access) until runner.py stops calling bootstrap()
-- for serve/once, or serve/once keeps using sfr_migrate until it does.
--
-- Statements below are safe to re-run (ALTER OWNER/GRANT are idempotent);
-- only CREATE ROLE needs the existence guard.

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

-- Baseline connect/usage. Adjust the database name if not using managed
-- Postgres's default (compose names it 'sfrentals').
GRANT CONNECT ON DATABASE sfrentals TO sfr_api, sfr_writer, sfr_migrate;
GRANT USAGE ON SCHEMA public TO sfr_api, sfr_writer, sfr_migrate;
GRANT CREATE ON SCHEMA public TO sfr_migrate;  -- new tables/matviews/indexes

-- --- sfr_migrate: DDL owner ------------------------------------------------
-- Owning the base tables gives sfr_migrate ALTER/DROP/CREATE INDEX rights
-- without superuser (matches every existing migration's ALTER TABLE / CREATE
-- INDEX / DROP CONSTRAINT pattern). schema_migrations is migrate.py's own
-- bookkeeping table -- migrate-owned, not readable by api/writer.
ALTER TABLE neighborhoods      OWNER TO sfr_migrate;
ALTER TABLE listings           OWNER TO sfr_migrate;
ALTER TABLE price_history      OWNER TO sfr_migrate;
ALTER TABLE rejected_listings  OWNER TO sfr_migrate;
ALTER TABLE scrape_runs        OWNER TO sfr_migrate;
ALTER TABLE schema_migrations  OWNER TO sfr_migrate;

-- Serial PK sequences (neighborhoods.id, price_history.id, scrape_runs.id)
-- follow their table's DDL ownership; nextval() access for writer-inserted
-- tables is granted separately below.
ALTER SEQUENCE neighborhoods_id_seq  OWNER TO sfr_migrate;
ALTER SEQUENCE price_history_id_seq  OWNER TO sfr_migrate;
ALTER SEQUENCE scrape_runs_id_seq    OWNER TO sfr_migrate;

-- Note for future migrations: CREATE EXTENSION postgis (0001_init.sql) needs
-- superuser (or a trusted-extension build) even for sfr_migrate; a brand-new
-- extension is a one-off superuser bootstrap step, not routine DDL.

-- --- Materialized views: owned by sfr_writer, not sfr_migrate --------------
-- REFRESH MATERIALIZED VIEW has no grantable ACL privilege pre-PG17 (the
-- MAINTAIN privilege lands in PG17; this stack pins postgis/postgis:16) --
-- only the owner (or superuser) may refresh. persist.py's refresh loop runs
-- unmodified once sfr_writer owns these, so ownership beats a superuser
-- workaround. sfr_migrate still needs to DROP/CREATE them across schema
-- changes (0006_hidden.sql did exactly this) -- solved by granting sfr_migrate
-- membership in sfr_writer just below, which lets it act as owner without
-- sfr_writer gaining any DDL rights back.
ALTER MATERIALIZED VIEW mv_price_trends       OWNER TO sfr_writer;
ALTER MATERIALIZED VIEW mv_neighborhood_stats OWNER TO sfr_writer;
ALTER MATERIALIZED VIEW mv_delist_norms       OWNER TO sfr_writer;
GRANT sfr_writer TO sfr_migrate;

-- A future migration that adds a new matview must also run
-- `ALTER MATERIALIZED VIEW <name> OWNER TO sfr_writer;` for its REFRESH to
-- work under the writer role -- mirror the three lines above.

-- --- sfr_api: SELECT-only, the API's read surface ---------------------------
-- Matches every FROM/JOIN in backend/sfrentals/api/queries.py + routes/meta.py.
GRANT SELECT ON
  neighborhoods, listings, price_history, rejected_listings, scrape_runs,
  mv_price_trends, mv_neighborhood_stats, mv_delist_norms
TO sfr_api;
-- mv_price_trends has no current API caller (queries.py favors direct
-- aggregates for trends) but persist.py refreshes it each cycle as a public
-- rollup by design (0002_matviews.sql) -- granted for when it's wired up.

-- --- sfr_writer: scrape-cycle writes + matview refresh ----------------------
-- SELECT is needed too: pipeline.py/persist.py read back listings/rejected
-- state for diffing, repost-group chaining, and idempotency checks.
GRANT SELECT ON neighborhoods TO sfr_writer;                    -- resolve() only
GRANT SELECT, INSERT, UPDATE ON listings TO sfr_writer;
GRANT SELECT, INSERT ON price_history, rejected_listings TO sfr_writer;
GRANT SELECT, INSERT, UPDATE ON scrape_runs TO sfr_writer;
GRANT USAGE, SELECT ON SEQUENCE price_history_id_seq, scrape_runs_id_seq
  TO sfr_writer;
-- No neighborhoods INSERT/UPDATE: seeding (geo/neighborhoods.seed) runs inside
-- runner.py's bootstrap() alongside migrate -- treated as migrate-owned
-- reference-data maintenance, not routine scrape traffic.
-- Matview REFRESH needs no explicit grant here: sfr_writer owns them (above).

-- --- Default privileges for future migrations -------------------------------
-- Applies automatically to new tables/sequences sfr_migrate creates (Postgres
-- buckets materialized views under "TABLES" for this purpose too). Baseline
-- assumes new tables follow the existing pattern (api-readable, scraper-
-- written); REVOKE explicitly in the migration if a future table shouldn't be.
ALTER DEFAULT PRIVILEGES FOR ROLE sfr_migrate IN SCHEMA public
  GRANT SELECT ON TABLES TO sfr_api;
ALTER DEFAULT PRIVILEGES FOR ROLE sfr_migrate IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE ON TABLES TO sfr_writer;
ALTER DEFAULT PRIVILEGES FOR ROLE sfr_migrate IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO sfr_writer;
