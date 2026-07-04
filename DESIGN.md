# SF Rental Market Analysis Dashboard — Design

Real-time San Francisco rental analytics from Craigslist. Serves prospective
renters, realtors, and investors with price trends, neighborhood comparison,
market velocity, and supply metrics. Personal/educational project, single-user.

Status: founding design. Decisions below are settled; this doc specifies them.

---

## 1. Scope

**In (v1)**
- Source: Craigslist `sfbay` → subarea `sfc` (SF proper), category `apa`
  (apartments/housing for rent). Search path `/search/sfc/apa`.
- Fresh-on-scrape "real-time": scraper every ~2h; dashboard shows "updated N min ago".
- Two-stage scam gate at ingest; scam listings never persisted.
- Analytics: price trends, neighborhood comparison, days-on-market/velocity,
  inventory by beds, rent-distribution histograms, price-cut & repost tracking,
  scam-rate trend.
- Neighborhood filtering via dropdown (normalized + polygon-validated).
- Filterable listing browser linking to Craigslist posts.

**Out (v1), designed-for**
- Map-drawn arbitrary-area filtering — data layer stores lat/lng so no schema
  change needed.
- Additional subareas — `subarea` column, not SF-hardcoded.
- Auth, websockets/SSE, historical backfill (impossible: trends accrue from launch).

**Non-goals (permanent)**
- No deal-detection. On Craigslist, below-market price is a *scam signal*, not a
  product feature.

---

## 2. Architecture

```
                          User's Mac (residential IP)
  ┌──────────────────────────────────────────────────────────────────────┐
  │  docker-compose                                                        │
  │                                                                        │
  │   ┌────────────┐   every ~2h    ┌───────────────────────────────┐     │
  │   │  scraper   │ ─────────────► │  Craigslist sfbay /sfc/apa    │     │
  │   │ (APSched)  │   polite GET   └───────────────────────────────┘     │
  │   │            │                                                       │
  │   │ fetch→diff→detail→parse→SCAM GATE→persist→refresh matviews        │
  │   └─────┬──────┘                            │ Haiku (ambiguous only)  │
  │         │                                   ▼                         │
  │         │                          ┌─────────────────┐                │
  │         ▼                          │  Claude API     │                │
  │   ┌──────────────┐                 │ claude-haiku-4-5│                │
  │   │  postgres 16 │◄────────────────┴─────────────────┘                │
  │   │  listings,   │                                                     │
  │   │  price_hist, │      ┌──────────┐         ┌──────────────────┐     │
  │   │  neighborhds,│◄─────│   api    │◄────────│  frontend        │     │
  │   │  rejected,   │ SQL  │ FastAPI  │  REST   │ React+Vite+TS    │     │
  │   │  scrape_runs,│─────►│          │────────►│ (nginx static)   │     │
  │   │  matviews    │      └──────────┘         └──────────────────┘     │
  │   └──────────────┘                                                     │
  └──────────────────────────────────────────────────────────────────────┘
```

Scraping runs from the residential IP to avoid Craigslist's datacenter-IP
blocking. The stack is portable to any VPS unchanged (IP-block risk noted §9).

**Services:** `postgres`, `api`, `scraper`, `frontend`. Scheduling lives inside
the scraper container (APScheduler — chosen over a bare loop for cron-style
scheduling, missed-run coalescing, and clean shutdown). `frontend` builds the
Vite bundle and serves static assets via nginx, proxying `/api` to `api`.

---

## 3. Stack

| Layer     | Choice                                    | Note |
|-----------|-------------------------------------------|------|
| Backend   | Python 3.12, FastAPI, uvicorn             | async, typed, OpenAPI free |
| Scraper   | httpx + selectolax                        | LLM-free parsing; selectolax over BS4 for speed on repeated cycles |
| DB        | PostgreSQL 16 + PostGIS                    | point-in-polygon, future map-draw |
| Migrations| Alembic                                   | versioned DDL |
| Scheduler | APScheduler (in scraper)                  | in-process cron |
| LLM       | Claude Haiku (`claude-haiku-4-5`)         | stage-2 scam classify only |
| Frontend  | React + Vite + TypeScript                 | |
| Charts    | **ECharts**                               | see below |
| Data fetch| TanStack Query                            | caching, refetch, "stale" UX |

**Charts — ECharts over Recharts.** Dashboard is chart-dense (multi-series
trend lines with percentile bands, histograms, later geo/heatmap). ECharts
handles large datasets, canvas rendering, and built-in zoom/brush without
per-chart React reconciliation cost. Recharts (SVG/React) is simpler but strains
on point count and lacks a maps story for the map-draw fast-follow.

**PostGIS.** Point-in-polygon for neighborhood assignment and the map-draw
fast-follow both want spatial ops in-DB. Adopting PostGIS now avoids a later
migration; `geometry(Point,4326)` for listings, `geometry(MultiPolygon,4326)`
for neighborhoods, GiST-indexed.

---

## 4. Data pipeline (every ~2h)

```
1. INDEX     fetch search-index pages for sfc/apa (paginated, ~120/page)
2. DIFF      collect post ids → subtract ids already in `listings`
                                          AND in `rejected_listings`
             → set of NEW ids to fetch; also mark ids present now (last_seen)
3. DETAIL    for each NEW id: GET detail page
             politely: 1 req / 2–3s jittered, retry w/ exp backoff (3x),
             ABORT run on repeated 403s (block signal) → log & alert
4. PARSE     price, beds, baths, sqft, hood_raw, lat/lng, title, body,
             attrs[], image_count, posted_at
5. SCAM GATE stage-1 rules → {reject | pass | ambiguous}
             ambiguous → stage-2 Haiku → {reject | pass}
             reject → write rejected_listings ledger row (NO content)
             pass   → continue
6. GEO       normalize hood_raw → neighborhood_id; validate/backfill via
             ST_Contains(polygon, point) using lat/lng
7. PERSIST   upsert listings; append price_history if price changed;
             detect reposts (fuzzy signature) → repost_group_id
8. LIFECYCLE ids in DB but absent this cycle → miss_count++;
             miss_count ≥ N (=3, ~6h) OR detail 404/expired → delisted_at=now
9. REFRESH   REFRESH MATERIALIZED VIEW CONCURRENTLY rollups
10. RECORD   scrape_runs row: counts, pages, errors, timing
```

**Politeness/idempotency.** Diff against both `listings` and
`rejected_listings` so a known scam is never re-fetched or re-classified. One
User-Agent, sequential requests, no concurrency to the origin.

**Repost detection.** Same physical unit relisted (often cheaper) gets a new CL
post id. Signature = geohash(lat/lng, ~7 chars ≈ 150m) + simhash(title+body).
On persist, match new listing against recent (≤90d) delisted listings within
signature distance; on hit, share `repost_group_id`. Enables true
time-on-market (chained across reposts) and price-cut tracking.

**Lifecycle.** `first_seen` on insert; `last_seen` every cycle present.
`delisted_at` when missing N=3 consecutive cycles or detail page returns
expired/404. `days_on_market = delisted_at − first_seen` (chained by
repost_group when present).

---

## 5. Scam gate

Two-stage gate. Goal: cheap, high-precision auto-decisions; LLM only for the
ambiguous middle. Est. cost: pennies/day at ~100–300 new listings/day, since
most are decided by rules.

**Stage 1 — deterministic rules (fast, in-process)**
- Auto-REJECT only on high-precision signals (conservative — false positives are
  unrecoverable, §6):
  - price ≥ ~50% below neighborhood×beds median comp AND (wire/off-platform
    language OR zero photos)
  - explicit wire-transfer / Zelle-before-viewing / "email me, I'm out of town"
    scam phrase patterns
  - contact-info-in-body funnels to off-platform + no photos
- Auto-PASS obvious cleans: price within comp band, photos present, no scam
  keywords, plausible attrs.
- Everything else → **ambiguous**.

**Stage 2 — Claude Haiku (`claude-haiku-4-5`)**
- Input: title + body (+ price, beds, comp median for context).
- Output: structured verdict via tool/JSON schema
  `{verdict: "clean"|"scam", confidence: 0..1, reason_code}`.
- `scam` → reject; `clean` → pass. Low-confidence scam still rejects (renter
  safety over recall of borderline-legit posts).

**Comps** for the below-market signal come from the current neighborhood×beds
median matview (self-referential but bootstrapped: until enough data, price rule
is disabled and only language/photo signals apply).

---

## 6. Scam persistence tradeoff (explicit)

Scam listings are **never** stored. Rejected at ingest. We keep only a minimal
ledger to (a) keep the pipeline idempotent and (b) power the scam-rate metric.

`rejected_listings`: `cl_post_id`, `stage` (`rule`|`llm`|`retro`), `reason_code`,
`rejected_at`. **No listing content.** `rule`/`llm` reject at ingest (listing
never stored); `retro` is the post-ingest second-look sweep that re-gates an
already-accepted, already-stored listing and soft-hides it (row kept,
`hidden_at` set) if later judged scam/invalid.

**Accepted tradeoff:** false positives are unrecoverable — no audit trail of
content to review a wrongful rejection. **Mitigation:** stage-1 rules auto-reject
only on high-precision signals; all ambiguity is deferred to the LLM rather than
rule-rejected.

---

## 7. Schema (DDL sketch)

```sql
CREATE EXTENSION IF NOT EXISTS postgis;

-- Official SF neighborhoods (seeded from city GeoJSON). Not SF-hardcoded elsewhere.
CREATE TABLE neighborhoods (
  id          smallserial PRIMARY KEY,
  name        text NOT NULL,
  subarea     text NOT NULL DEFAULT 'sfc',     -- future subareas
  geom        geometry(MultiPolygon, 4326) NOT NULL,
  UNIQUE (subarea, name)
);
CREATE INDEX ON neighborhoods USING gist (geom);

CREATE TABLE listings (
  cl_post_id      bigint PRIMARY KEY,          -- Craigslist post id
  subarea         text  NOT NULL DEFAULT 'sfc',
  title           text  NOT NULL,
  body            text,
  price           integer,                     -- USD/month
  beds            smallint,                    -- 0 = studio
  baths           numeric(3,1),
  sqft            integer,
  hood_raw        text,                        -- CL free-text "hood"
  neighborhood_id smallint REFERENCES neighborhoods(id),
  lat             double precision,
  lng             double precision,
  geom            geometry(Point, 4326),       -- generated from lat/lng
  image_count     smallint,
  attrs           jsonb,                       -- laundry, parking, pets, etc.
  url             text NOT NULL,
  posted_at       timestamptz,                 -- CL post timestamp
  first_seen      timestamptz NOT NULL DEFAULT now(),
  last_seen       timestamptz NOT NULL DEFAULT now(),
  delisted_at     timestamptz,
  miss_count      smallint NOT NULL DEFAULT 0,
  repost_group_id uuid,                        -- shared across relists of a unit
  signature       text                         -- geohash+simhash for repost match
);
CREATE INDEX ON listings (neighborhood_id, beds);
CREATE INDEX ON listings (delisted_at);        -- active = delisted_at IS NULL
CREATE INDEX ON listings (repost_group_id);
CREATE INDEX ON listings USING gist (geom);
CREATE INDEX ON listings (first_seen);

CREATE TABLE price_history (
  id          bigserial PRIMARY KEY,
  cl_post_id  bigint NOT NULL REFERENCES listings(cl_post_id),
  price       integer NOT NULL,
  observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON price_history (cl_post_id, observed_at);

-- Scam ledger: idempotency + scam-rate. NO content.
CREATE TABLE rejected_listings (
  cl_post_id  bigint PRIMARY KEY,
  stage       text NOT NULL CHECK (stage IN ('rule','llm','retro')),
  reason_code text NOT NULL,
  rejected_at timestamptz NOT NULL DEFAULT now()
);

-- One row per scrape cycle. Powers "last updated" + ops.
CREATE TABLE scrape_runs (
  id            bigserial PRIMARY KEY,
  started_at    timestamptz NOT NULL,
  finished_at   timestamptz,
  status        text NOT NULL DEFAULT 'running', -- running|ok|blocked|error
  pages_fetched integer NOT NULL DEFAULT 0,
  new_count     integer NOT NULL DEFAULT 0,
  delisted_count integer NOT NULL DEFAULT 0,
  rejected_rule integer NOT NULL DEFAULT 0,
  rejected_llm  integer NOT NULL DEFAULT 0,
  parse_errors  integer NOT NULL DEFAULT 0,
  error         text
);
```

**Rollups (materialized views, `REFRESH ... CONCURRENTLY` post-cycle):**

```sql
-- Daily median/p25/p75 rent by neighborhood × beds.
CREATE MATERIALIZED VIEW mv_price_trends AS
SELECT neighborhood_id, beds, date_trunc('day', first_seen) AS day,
       percentile_cont(0.25) WITHIN GROUP (ORDER BY price) AS p25,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median,
       percentile_cont(0.75) WITHIN GROUP (ORDER BY price) AS p75,
       count(*) AS n
FROM listings WHERE price IS NOT NULL
GROUP BY 1,2,3;

-- Neighborhood comparison snapshot (active listings).
CREATE MATERIALIZED VIEW mv_neighborhood_stats AS
SELECT neighborhood_id,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median_rent,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY price::numeric
         / NULLIF(sqft,0)) FILTER (WHERE sqft>0) AS median_ppsf,
       count(*) AS inventory
FROM listings WHERE delisted_at IS NULL AND price IS NOT NULL
GROUP BY 1;
```

Week-over-week change and velocity are computed from `mv_price_trends` history
and `listings.first_seen/delisted_at` respectively; both queryable without extra
matviews at current volume, promoted to matviews if latency demands.

---

## 8. API (REST)

Small surface. JSON, read-only (writes come only from the scraper).

| Method GET | Query params | Returns |
|------------|--------------|---------|
| `/api/stats/trends` | `hood`, `beds`, `window` (e.g. 90d) | time series of p25/median/p75, n per day |
| `/api/stats/neighborhoods` | — | comparison table: median_rent, median_ppsf, inventory, wow_change |
| `/api/stats/velocity` | `hood`, `beds` | days-on-market distribution, median DOM |
| `/api/stats/distribution` | `hood`, `beds`, `window` | rent histogram buckets |
| `/api/stats/inventory` | `hood` | active counts by beds |
| `/api/stats/price-cuts` | `window` | reposts/price-cut events, avg cut % |
| `/api/stats/scam-rate` | `window` | rejected/(rejected+accepted) per day, by stage |
| `/api/listings` | `hood`, `beds`, `min_price`, `max_price`, `min_sqft`, `active`, `sort`, `page` | paginated clean listings |
| `/api/meta/last-run` | — | last scrape_runs row → powers "updated N min ago" + health |
| `/api/meta/neighborhoods` | — | dropdown source (id, name) |

Query params validated via Pydantic models; consistent pagination envelope
`{data, page, total}`.

---

## 9. Frontend

Two pages, clean enterprise feel, global filter bar (neighborhood dropdown,
beds, date window) persisted in URL query state.

**Dashboard**
- Header: "Updated N min ago" + run-health chip (ok/blocked/error) from
  `/api/meta/last-run`.
- Trend chart: median line with p25–p75 band, multi-series by beds (ECharts).
- Neighborhood comparison table: median rent, $/sqft, inventory, WoW % (sortable).
- Velocity: median DOM + DOM distribution.
- Distribution: rent histogram for current filters.
- Inventory by beds; scam-rate trend (small ops-flavored chart).

**Listings**
- Filterable/sortable table: price, beds, neighborhood, sqft, posted date, DOM;
  row links out to the Craigslist post. All listings are clean → no scam badges.

TanStack Query drives fetch/cache and the stale-time refetch that realizes the
fresh-on-scrape UX (poll `/api/meta/last-run`; refetch views on new run id).

---

## 10. Ops

- **docker-compose:** `postgres` (named volume), `scraper` (APScheduler, restart
  unless-stopped), `api`, `frontend` (nginx). `api`/`scraper` share the DB DSN
  and `ANTHROPIC_API_KEY` via env.
- **Scheduling:** APScheduler cron `*/2h` inside scraper; `coalesce=True`,
  `max_instances=1` so a slow run never overlaps.
- **Logging:** structured JSON (structlog) to stdout; one correlation id per
  scrape run. `scrape_runs` is the durable ops record.
- **Health:** dashboard surfaces last run status/age; a run marked `blocked`
  (repeated 403s) or `error` shows a warning chip.
- **Secrets:** `.env` (gitignored) for `ANTHROPIC_API_KEY`, DB creds.
- **Backups:** nightly `pg_dump` to a local volume (data is unbackfillable, §11).

---

## 11. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Craigslist ToS prohibits scraping | Personal/educational, non-commercial, single subarea, ~1 req/2–3s, respectful backoff, abort on block. |
| IP blocking (403s) | Residential IP; sequential polite requests; exp backoff; abort-and-alert on repeated 403; run marked `blocked`. |
| HTML structure drift | Parser unit tests over saved fixture snapshots; alert on parse-rate/field-null-rate drop per run. |
| Scam false positives | Conservative high-precision rules; ambiguity → LLM, not rule-reject. Unrecoverable by design (§6). |
| `hood_raw` free-text messiness | Normalize map + PostGIS point-in-polygon backfill/validation from lat/lng. |
| No historical backfill | Trends accrue from launch day; communicated in UI (short windows early). |
| Comp bootstrap (scam price rule needs comps) | Price signal disabled until sufficient volume; language/photo signals still active. |
| LLM cost/latency creep | Only ambiguous middle hits Haiku; batch within a run; cost tracked per run. |

---

## 12. Roadmap

- **M1 — Ingest core:** scraper (index→diff→detail→parse), schema/migrations,
  scam gate (rules + Haiku), rejected ledger, scrape_runs.
- **M2 — Aggregates + API:** matviews, rollups, FastAPI endpoints, last-run meta.
- **M3 — Dashboard UI:** React app, trend/comparison/velocity/distribution
  charts, filters, listings table, freshness/health.
- **M4 — Lifecycle/repost polish:** delist detection tuning, repost chaining,
  price-cut & scam-rate analytics.
- **Future:** map-draw geo filtering (PostGIS + ECharts maps), more subareas,
  alerting/notifications.

---

## 13. Negotiation-intelligence layer

A transparency-first layer over the same clean listing corpus: where does a
renter have leverage, and *why*. No opaque scores — the model is five named
components, each with raw inputs and its own sample size, combined by a rule
anyone can audit. Thin data renders honestly rather than faking confidence.

**Leverage model.** Per listing, five components:
- `price_position` — percentile within its active hood×beds comp bucket (null
  below `min_sample=4`).
- `market_time` — DOM ÷ bucket median days-to-delist (trailing 90d), with a
  citywide per-beds fallback when the local norm is thin (`norm_min_sample=5`).
- `cuts` — count and cumulative % of downward price changes.
- `repost_persistence` — repost-group size and total group market-time.
- `competition` — active comps in the bucket (the renter's alternatives).

**Tier rule.** One point per satisfied signal — `market_time` ratio > 1.5; any
cut; net cut ≥ 5%; repost group ≥ 3; percentile ≥ 0.75 *and* actives ≥ 8.
**strong** ≥ 3 pts, **moderate** ≥ 1, else **limited**. Tier is **null** when
neither market anchor (`price_position`/`market_time`) has data — the weaker
signals alone can't grade. The full spec is served self-describing at
`GET /api/meta/methodology` and rendered on the `/methodology` page.

**Delist norms.** A `delist_norms` matview holds trailing-90d median
days-to-delist per hood×beds (with citywide per-beds fallback), the anchor for
`market_time`. Refreshed on the aggregate cycle alongside the comp rollups.

**Routes.**
- `/listing/:id` — per-listing intelligence (leverage components, price
  timeline, market-position band, repost chain). Works for active *and*
  delisted listings: once the Craigslist post dies, this page is the surviving
  record, with a post-mortem banner.
- `/gone` — recently-delisted archive feed (`/listings?status=delisted`),
  carrying `delisted_at`/`final_price`/`total_cut_pct`.
- `/methodology` — the credibility artifact; the live model spec plus
  hand-written notes on every other derived number.
- Dashboard **Negotiation Climate** section: leverage mix, time-to-delist,
  cut watch, biggest active cuts (rows link to `/listing/:id`).

**Honest-data policy.** Sample size `n` shown wherever a statistic appears;
thin buckets dimmed, not dropped; a delisting is **never** reported as a
confirmed rental (a post can vanish for many reasons). Rejected (scam) listings
are never persisted, so absence of an intelligence page = filtered at ingest.
