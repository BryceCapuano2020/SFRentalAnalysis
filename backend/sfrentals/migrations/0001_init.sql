-- Core ingest schema (DESIGN §7). Postgres 16 + PostGIS.
CREATE EXTENSION IF NOT EXISTS postgis;

-- Official SF neighborhoods, seeded from city GeoJSON. Not SF-hardcoded elsewhere.
CREATE TABLE neighborhoods (
  id       smallserial PRIMARY KEY,
  name     text NOT NULL,
  subarea  text NOT NULL DEFAULT 'sfc',
  geom     geometry(MultiPolygon, 4326) NOT NULL,
  UNIQUE (subarea, name)
);
CREATE INDEX neighborhoods_geom_gist ON neighborhoods USING gist (geom);

CREATE TABLE listings (
  cl_post_id      bigint PRIMARY KEY,
  subarea         text  NOT NULL DEFAULT 'sfc',
  title           text  NOT NULL,
  body            text,
  price           integer,
  beds            smallint,                    -- 0 = studio
  baths           numeric(3,1),
  sqft            integer,
  hood_raw        text,
  neighborhood_id smallint REFERENCES neighborhoods(id),
  lat             double precision,
  lng             double precision,
  -- Generated point geometry; NULL when coords absent.
  geom            geometry(Point, 4326)
                    GENERATED ALWAYS AS (
                      CASE WHEN lat IS NOT NULL AND lng IS NOT NULL
                           THEN ST_SetSRID(ST_MakePoint(lng, lat), 4326) END
                    ) STORED,
  image_count     smallint,
  attrs           jsonb,
  url             text NOT NULL,
  posted_at       timestamptz,
  first_seen      timestamptz NOT NULL DEFAULT now(),
  last_seen       timestamptz NOT NULL DEFAULT now(),
  delisted_at     timestamptz,
  miss_count      smallint NOT NULL DEFAULT 0,
  repost_group_id uuid,
  signature       text
);
CREATE INDEX listings_hood_beds ON listings (neighborhood_id, beds);
CREATE INDEX listings_delisted   ON listings (delisted_at);   -- active = delisted_at IS NULL
CREATE INDEX listings_repost     ON listings (repost_group_id);
CREATE INDEX listings_geom_gist  ON listings USING gist (geom);
CREATE INDEX listings_first_seen ON listings (first_seen);
CREATE INDEX listings_signature  ON listings (signature);

CREATE TABLE price_history (
  id          bigserial PRIMARY KEY,
  cl_post_id  bigint NOT NULL REFERENCES listings(cl_post_id),
  price       integer NOT NULL,
  observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX price_history_post ON price_history (cl_post_id, observed_at);

-- Scam ledger: idempotency + scam-rate. NO listing content (DESIGN §6).
CREATE TABLE rejected_listings (
  cl_post_id  bigint PRIMARY KEY,
  stage       text NOT NULL CHECK (stage IN ('rule','llm')),
  reason_code text NOT NULL,
  rejected_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX rejected_rejected_at ON rejected_listings (rejected_at);

-- One row per scrape cycle. Powers "last updated" + ops.
CREATE TABLE scrape_runs (
  id             bigserial PRIMARY KEY,
  started_at     timestamptz NOT NULL DEFAULT now(),
  finished_at    timestamptz,
  status         text NOT NULL DEFAULT 'running',  -- running|ok|blocked|error
  pages_fetched  integer NOT NULL DEFAULT 0,
  new_count      integer NOT NULL DEFAULT 0,
  delisted_count integer NOT NULL DEFAULT 0,
  rejected_rule  integer NOT NULL DEFAULT 0,
  rejected_llm   integer NOT NULL DEFAULT 0,
  parse_errors   integer NOT NULL DEFAULT 0,
  error          text
);
CREATE INDEX scrape_runs_started ON scrape_runs (started_at DESC);
