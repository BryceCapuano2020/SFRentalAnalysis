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
  inventory by beds, rent by bedrooms (median + p25/p75 range), repost tracking,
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
User-Agent, sequential requests, no concurrency to the origin. robots.txt is
fetched + cached per host and honored before every request (`respect_robots`,
default on): a `Disallow`'d URL aborts the fetch instead of proceeding, and a
`Crawl-delay` folds into the jittered pacing as `max(jitter, crawl_delay)`. A
missing/unreachable robots.txt fails open (allow), since Craigslist has no
blanket disallow on scraped paths and a transient outage there shouldn't halt
the scrape (scraper/client.py `PoliteClient`).

**Repost detection.** Same physical unit relisted (often cheaper) gets a new CL
post id. Signature = geohash(lat/lng, ~7 chars ≈ 150m) + simhash(title+body).
On persist, match new listing against recent (≤90d) delisted listings within
signature distance; on hit, share `repost_group_id`. Enables true
time-on-market chained across reposts.

**Lifecycle.** `first_seen` on insert; `last_seen` every cycle present.
`delisted_at` when missing N=3 consecutive cycles or detail page returns
expired/404. `days_on_market = delisted_at − first_seen` (chained by
repost_group when present).

**Transaction shape.** Steps 1–6 (INDEX/DIFF/DETAIL/PARSE/SCAM GATE) run on an
autocommit connection — no DB transaction held open across the network/LLM
calls, which over a WAN can idle-in-transaction for minutes and trip
managed-Postgres timeouts / block vacuum. Step 7–8 (PERSIST/LIFECYCLE) commit
in one short write transaction with no network. Step 9 (REFRESH) runs on its
own connection after that commit, so a matview-refresh failure only fails the
refresh, never rolls back the cycle's writes. `scrape_runs` starts its own row
(status `running`) in a separate leading transaction, committed immediately,
so a crash mid-cycle leaves a visible orphan rather than silence; the next
cycle flips any leftover `running` row to `interrupted` before it starts.

**Parser-drift detection.** Step 10 (RECORD) also computes each tracked
field's (`price`/`beds`/`sqft`/`lat`/`lng`) NULL fraction over the cycle's
freshly-parsed listings and stores it as `scrape_runs.null_rates` (jsonb). A
field ≥50% NULL and ≥0.3 above the prior run's rate is "suspected drift" (e.g.
a renamed price selector) and marks the run `degraded` instead of `ok`, so a
silently-corrupting parser surfaces in run health rather than reading clean.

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
  - price < 45% of a mature CITYWIDE per-bed median (the fallback comp used
    when the listing's own neighborhood×beds bucket is too thin to trust) —
    a soft-floor band above the $1k/bed hard floor below, closing the gap
    where a thin-neighborhood scam used to slip past a permissive ambiguous
    factor to a price-conservative LLM. 45–65% of the citywide median still
    only defers to the LLM (`below_market_citywide`); ≥65% is untouched, so a
    legitimately cheap hood (Bayview) at 60–70% of citywide survives.
  - price under the per-bedroom hard floor ($1k/bed) — a deterministic,
    comp-independent backstop for when a thin/poisoned comp bucket disarms
    the below-market rule above. Accepted tradeoff: a rare, deeply-subsidized
    BMR/affordable multi-bed unit could in theory false-reject under this
    floor; those are rare on Craigslist and the deterministic backstop is
    worth it.
  - explicit wire-transfer / Zelle-before-viewing / "email me, I'm out of town"
    scam phrase patterns
  - contact-info-in-body funnels to off-platform + no photos
  - classic scam NARRATIVES, comp- and price-independent (catches a scam
    priced AT market, which every price-based signal above structurally
    cannot): keys mailed/shipped/couriered to the renter, renting sight-
    unseen paired with a payment ask, deposit/first-month wired before any
    viewing, or a deployed/absentee-landlord story used as the reason
    payment must be remote (`scam_narrative`, `rules.narrative_scam_signal`).
    Softer single tells — trust/religious vocab as a selling point, generic
    "relocated" narrative paired with a contact-only funnel, or an
    application redirect to an external site/form — defer to the LLM
    (`scam_narrative_review`) rather than auto-reject.
- Auto-PASS obvious cleans: price within comp band, photos present, no scam
  keywords, plausible attrs.
- Everything else → **ambiguous**.

**Stage 2 — Claude Haiku (`claude-haiku-4-5`)**
- Input: title + body (+ price, beds, comp median for context).
- Output: structured verdict via tool/JSON schema
  `{verdict: "clean"|"scam", confidence: 0..1, reason_code}`.
- `scam` → reject; `clean` → pass. Low-confidence scam still rejects (renter
  safety over recall of borderline-legit posts).

**Confidence drives audit/cadence, never the verdict.** A `scam` verdict below
`settings.scam_lowconf_threshold` (default 0.5) still rejects, but its
`reason_code` gets an `_lowconf` suffix — a free audit tag on the
`rejected_listings` ledger / `hidden_reason` for calibration review, with zero
change to gate behavior. On the sweep's LLM band re-review
(`sweep.py::llm_band_review`), a low-confidence `clean` verdict is left
unstamped (mirroring the fail-open non-stamp) so the row re-enters review next
cycle instead of waiting the full `regate_review_ttl_days`. Churn guard: this
fast lane only applies within one TTL window of the listing's `first_seen`; a
row still shaky after that has had ample looks and falls back to the normal
stamped cadence, bounding worst-case extra LLM calls to one TTL period per
listing.

**Comps** for the below-market signal come from the current neighborhood×beds
median matview (self-referential but bootstrapped: until enough data, price rule
is disabled and only language/photo signals apply).

**Second-look sweep** (`sweep.py`, cheapest-first per cycle): (1) extreme-tier
auto-hide against matured comps (`regate_below_market`), the CITYWIDE
soft-floor band (`regate_below_market_citywide`, <45% of a mature citywide
per-bed median), the per-bedroom luxury cap (`regate_over_cap`), the
per-bedroom hard floor (`regate_below_floor`), and the reject-tier scam
narrative/contact scan (`regate_narrative` — comp- and price-independent, so
it's the one pass here that catches a scam priced AT market); (2) scam-ring condemnation — a near-dup
sibling (body simhash Hamming ≤3) of a Craigslist-flagged (ground-truth)
listing is soft-hidden as `scam_ring_cl`, UNLESS it shares the flagged post's
`repost_group_id`, in which case the GROUP's shape decides rather than a flat
skip: `match_repost_group` links CONCURRENT template-farm duplicates the same
way it chains true sequential relists, so a farm-shaped group (concurrent
members, spanning ≥2 hoods or a >`FARM_PRICE_SPREAD` ask — price spread alone
suffices) is condemned as `scam_ring_group`, while a relist-shaped group
(sequential, one hood, one price) keeps the skip. A second seed source feeds
the same condemnation pass: a listing delisted within `fast_delist_hours` of
posting AND priced under `BELOW_MARKET_CITYWIDE_FACTOR` × a mature citywide
median — fast delisting ALONE is a noisy signal (most 6-24h delists are
legit churn, ~$3,000 avg ask), but fast-delist AND below-market is
high-precision (307 of 681 fast-delisted 1BRs were also below-market), so
that corroboration is enough to seed condemnation of the seed's still-live
fingerprint siblings, preventing clones rather than only retro-cleaning the
already-gone row. Its condemnations carry a distinct `scam_ring_fastdelist`
reason (same guardrails, cap, and lookback window as the `cl_flagged` source)
so the corpus stays traceable to which seed type caught it. (3) LLM band re-review — the
below-market ambiguous band, PLUS any active listing whose own stored
fingerprint is farm-shaped-duplicated (tagged `dup_corroborated_review`)
regardless of price, so a template-farm listing sitting at a plausible price
still gets a second look; both sources share one TTL/cap/ordering governor.
(4) Auto-exoneration — see §6.

---

## 6. Scam persistence tradeoff (explicit)

Scam listings are never *served*. Ingest rejects are gated at two stages
(`rule`, `llm`); a content-free ledger always survives them for audit and
idempotency. What differs, since the bounded quarantine below, is whether the
listing *content* also survives, and for how long.

`rejected_listings`: `cl_post_id`, `stage` (`rule`|`llm`|`retro`), `reason_code`,
`rejected_at`. **No listing content, ever, in this table.** `retro` is the
post-ingest second-look sweep that re-gates an already-accepted, already-stored
listing and soft-hides it (row kept, `hidden_at` set) if later judged
scam/invalid — that row was always kept in full; unaffected by this section.

**`llm` rejects: never stored**, exactly as originally designed. The stage-2
LLM adjudicates the ambiguous middle where a wrongful call is more likely and
harder to characterize in one reason code, so its rejects stay maximally
conservative — content-free ledger row only.

**`rule` rejects: quarantined, not discarded.** The largest single reject
bucket (`implausible_price`, the majority of stage-1 hard rejects) was, before
this change, unrecoverable by construction — no audit trail existed to measure
or reverse a wrongful rule-reject, even though rules are deliberately the
highest-precision, most mechanically-checkable stage. That's now fixed:
a `rule`-stage reject is persisted via the normal `upsert_listing` path, then
immediately soft-hidden with `hidden_reason = 'quarantine:<reason_code>'`
(`scraper/pipeline.py::_persist_cycle`, before that cycle's sweep runs) —
same connection/transaction as the rest of the cycle's writes. The
`rejected_listings` row is still written exactly as before (`stage='rule'`),
so nothing about the permanent ledger or the metrics built on it changes.

A quarantined row is hidden by the same mechanism as any other hide
(`hidden_at`/`hidden_reason`), so it inherits every existing hidden-row
guarantee for free: excluded from every read surface, every comp/median
calculation, and every matview — renters never see it, exactly as §6
originally promised. It differs from an ordinary hide only in being purged
outright, not indefinitely retained or exoneration-eligible (below).

**TTL and purge:** `settings.quarantine_ttl_days` (default 30) — chosen to
match the original "content lives at most 30d" spirit of a *live* Craigslist
posting's own natural lifetime, not an arbitrary number. Past the TTL, the
listing row and its `price_history` are hard-deleted (child row first, FK) by
`maintenance.purge_expired_quarantine` — run automatically every scrape cycle
(cheap, bounded `DELETE`) and also exposed for manual/cron use
(`python -m sfrentals.maintenance --purge-quarantine`). The `rejected_listings`
ledger row is never touched by the purge — it's the one thing about a rule
reject that's still permanent, matching the original design.

**Metrics integrity** (the reason this is safe to ship): quarantining a row
must not shift what any existing metric measures.
- `scam_rate`: unaffected. Its `accepted` CTE already selects `hidden_at IS
  NULL`; its `rej` CTE reads `rejected_listings` directly, not `listings` — so
  a quarantine row was never at risk of being double-counted as accepted, and
  its `stage='rule'` ledger row counts exactly as it always did.
- `gate_accuracy` M1 (escape rate): unaffected for the same reason — its
  "accepted" cohort is `hidden_at IS NULL`.
- `gate_accuracy` M2 (wrongful-hide rate): **excludes** quarantine rows
  (`hidden_reason NOT LIKE 'quarantine:%'` in `api/queries.gate_accuracy`). M2
  measures false positives from the second-look *sweep*'s own hides; folding
  in ingest-time rule rejects — a different population, audited for a
  different reason — would muddy that read.
- **Auto-exoneration**: quarantine rows are excluded from
  `exoneration_candidates` (`hidden_reason NOT LIKE 'quarantine:%'`). They are
  audit data awaiting their TTL, not a sweep hide with a self-heal path to
  appeal.
- **Hidden-recheck pass**: quarantine rows are *not* excluded here
  (`persist.hidden_needing_recheck` has no `hidden_reason` filter at all) —
  their recheck outcomes (did Craigslist itself flag it? did it delist
  organically?) are exactly the wrongful-rule-reject evidence this whole
  change exists to collect, so they're allowed into that pass under its
  existing cap like any other hidden row.

**Accepted tradeoff (residual):** a wrongful `llm`-stage reject is still
unrecoverable, same as before — that stage's ambiguity makes a bounded
quarantine less clean to reason about, so it's out of scope here.
**Mitigation:** stage-1 rules auto-reject only on high-precision signals; all
ambiguity is deferred to the LLM rather than rule-rejected.

**Gate-accuracy instrumentation** quantifies this tradeoff instead of leaving it
anecdotal. Two ground-truth-harvesting passes run each cycle (`scraper/pipeline.py`,
capped for politeness — `max_delist_rechecks`/`max_hidden_rechecks`):
- The existing delist-reason recheck retro-hides `cl_flagged` verdicts — CL
  confirming a scam we accepted.
- A new hidden-listing recheck (`hidden_at IS NOT NULL AND delisted_at IS NULL`,
  7d TTL, 45d cutoff) re-fetches our own hides to see whether CL later agreed
  (flagged), the listing delisted organically (expired/deleted — also
  consistent with a correct hide), or it's still just sitting there live.

`api/queries.gate_accuracy` (`/stats/gate-accuracy`) turns these into two rates:
**M1 escape rate** = accepted listings CL later flagged (false negatives) and
**M2 wrongful-hide rate** = our hides later proven legit — live 30d+ after
hiding, or delisted organically (false positives). Surfaced on the Dashboard
next to the volume-only scam-rate tile.

**Auto-exoneration** (`sweep.exonerate_hidden`, pass 4 of the second-look
sweep) closes the loop: a *hidden* listing is stored, not discarded (unlike a
rule/LLM reject), so unlike §6's "unrecoverable" tradeoff, a wrongful hide has
a bounded self-heal path. Conservative and reason-aware, since blocking a real
listing is as bad as missing a scam — but a scammer's post also stays live
until flagged, so this only ever acts on POSITIVE proof the hide's basis is
gone, never on absence of evidence:
- **`cl_flagged` / `scam_ring_cl` / `scam_ring_group`, or any row ever
  recheck-confirmed `flagged`** — CL's own ground truth (or a content tie to
  it). Never exonerated, full stop.
- **`below_market_scam`** (the extreme-tier hood-tier auto-hide) — the hide's
  basis IS the price fact, so it's re-checked directly: recompute the current
  mature, deduped comp median (`persist.comp_median`, the same helper
  `regate_below_market` and ingest use). Exonerate once the ask is no longer
  `<= BELOW_MARKET_REJECT_FACTOR` × a trustworthy hood median — including if
  the bucket has since gone thin or fallen back to citywide, since neither of
  those ever hood-tier auto-hides in the first place.
- **`below_market_citywide_scam`** (the extreme-tier CITYWIDE soft-floor
  auto-hide, `persist.regate_below_market_citywide`) — same treatment against
  the wider citywide median: recompute `persist.comp_median` with the
  neighborhood forced to unknown (the citywide-only basis this hide used), and
  exonerate once the ask is no longer `< BELOW_MARKET_CITYWIDE_REJECT_FACTOR`
  × the current citywide median, or that bucket itself has gone thin.
- **`above_price_cap`** (the per-bedroom luxury-ceiling auto-hide,
  `persist.regate_over_cap`) — same treatment: the hide's basis is the
  price/beds fact, so recompute `scam.rules.luxury_price_cap(beds)` and
  exonerate only if the current price has genuinely dropped back under it.
  Staying merely `live` on CL proves nothing here — an ultra-luxury listing
  is never fraudulent, so it would sit there live indefinitely and the
  generic "positive innocence" branch below would wrongly resurrect it on a
  21-day timer.
- **`below_price_floor`** (the per-bedroom hard-floor auto-hide,
  `persist.regate_below_floor`) — same treatment: the hide's basis is the
  price/beds fact, so recompute `scam.rules.price_floor(beds)` and exonerate
  only if the current price has genuinely risen back to/above it. Staying
  merely `live` on CL proves nothing here either — a scam-bait listing just
  sits there live forever — only the price fact itself clearing the floor can.
- **everything else** (LLM/band hides) — positive innocence only: a `live`
  hidden-recheck outcome held `>= EXONERATION_INNOCENCE_DAYS` (21d) past
  `hidden_at`. An `expired`/`gone_404` outcome, or none yet, is the *absence*
  of evidence (a patient scammer that just never got flagged) and never
  unhides on its own. 21d is deliberately short of `WRONGFUL_HIDE_PROOF_DAYS`
  (30, M2's audit-metric bar) — this is a proactive self-heal, not the
  stricter metric, and the two are allowed to disagree.

**Safety rails:** capped at `exoneration_cap` (default 5) reversals/cycle — a
misconfigured criterion must not mass-resurrect. A row is exonerated at most
once ever: `listings.exonerated_at` is a permanent flap guard, set on
exoneration and never cleared, so a row re-hidden later by fresh evidence
simply stays hidden (no unhide/re-hide flapping) — the simplest mechanism that
satisfies it, reusing no new query shape beyond one more predicate.

**Ledger/metrics on exoneration:** exoneration goes through `persist.unhide_
listings` (clears `hidden_at`/`hidden_reason`) plus two more writes a plain
unhide doesn't do, both to keep stats honest: (1) the `rejected_listings`
`stage='retro'` row is **deleted**, not kept — `scam_rate` partitions listings
into accepted (`hidden_at IS NULL`) XOR rejected (a ledger row exists) and
would double-count a listing that's genuinely accepted again if its retro row
lingered; a plain `unhide_listings` call elsewhere still keeps the ledger row
for audit, since only exoneration's stricter, positive-evidence bar earns the
cleanup. (2) `hidden_recheck_outcome`/`hidden_rechecked_at` are cleared so a
future re-hide starts a fresh recheck cycle rather than inheriting a stale
terminal outcome. `gate_accuracy`'s M1/M2 need no special-casing: both read
`hidden_at`/`hidden_reason` directly off `listings`, so a cleared `hidden_at`
correctly drops the row out of "currently hidden" cohorts on its own.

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
  signature       text,                        -- geohash+simhash for repost match
  hidden_at       timestamptz,                 -- retro-hide (§6): soft-hidden,
                                                -- row kept, excluded from the comp set
  hidden_reason   text,                        -- why hide_listings hid it (e.g. cl_flagged)
  delist_reason   text                         -- CL's own removal verdict on recheck
);
CREATE INDEX ON listings (neighborhood_id, beds);
CREATE INDEX ON listings (delisted_at);        -- active = delisted_at IS NULL
CREATE INDEX ON listings (repost_group_id);
CREATE INDEX ON listings USING gist (geom);
CREATE INDEX ON listings (first_seen);
CREATE INDEX ON listings (signature text_pattern_ops);  -- repost prefix-LIKE
                                                          -- match (0011); plain
                                                          -- btree can't serve it
CREATE INDEX listings_comp_bucket ON listings (neighborhood_id, beds, price)
  WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL;
  -- comp median access path (0012): matches the comp-set predicate
  -- (comps.py) exactly so the query index-scans it.

ALTER TABLE listings ADD CONSTRAINT listings_price_positive
  CHECK (price IS NULL OR price > 0);
ALTER TABLE listings ADD CONSTRAINT listings_beds_nonneg
  CHECK (beds IS NULL OR beds >= 0);            -- (0014)
ALTER TABLE listings SET (autovacuum_vacuum_scale_factor = 0.05);
ALTER TABLE price_history SET (autovacuum_vacuum_scale_factor = 0.05);
  -- both churn every cycle (delist/repost + new price rows); vacuum 4x more
  -- often than the 20%-dead-tuples default (0014).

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
  status        text NOT NULL DEFAULT 'running',
    -- running|ok|degraded|blocked|error|interrupted (free text, no CHECK, so
    -- adding a value never needs a migration). degraded = otherwise-ok run
    -- with an LLM fail-open, suspected parser drift, or a blind image-dup
    -- signal (photos claimed, zero hashes captured) (0010/0013/0017).
    -- interrupted = orphaned 'running' row from a crashed process, flipped by
    -- reconcile_orphaned_runs() at the next cycle's start.
  pages_fetched integer NOT NULL DEFAULT 0,
  new_count     integer NOT NULL DEFAULT 0,
  delisted_count integer NOT NULL DEFAULT 0,
  rejected_rule integer NOT NULL DEFAULT 0,
  rejected_llm  integer NOT NULL DEFAULT 0,
  parse_errors  integer NOT NULL DEFAULT 0,
  llm_failopen  integer NOT NULL DEFAULT 0,  -- ambiguous rows admitted unjudged (0010)
  image_hash_missing_count integer NOT NULL DEFAULT 0,
    -- rule-PASS rows demoted 'image_hash_missing': photos claimed, zero image
    -- hashes captured -- the image-dup signal was blind for them (0017)
  null_rates    jsonb,                       -- per-field NULL rate this cycle (0013, §4)
  error         text
);

-- Retention (sfrentals.maintenance, not scheduled — run manually/cron): rows
-- delisted longer than the window (default 365d) move here out of the hot
-- tables, never hard-deleted (a listing's detail page is the surviving
-- record once it's gone from CL). `LIKE ... INCLUDING DEFAULTS` only — no
-- PK/FK/indexes, since archived rows take no further writes or hot-path
-- lookups (0015).
CREATE TABLE listings_archive (LIKE listings INCLUDING DEFAULTS);
CREATE TABLE price_history_archive (LIKE price_history INCLUDING DEFAULTS);
```

**Rollups (materialized views, `REFRESH ... CONCURRENTLY` post-cycle):**

```sql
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

Week-over-week change and velocity are computed straight from
`listings.first_seen/delisted_at`; both queryable without extra matviews at
current volume, promoted to matviews if latency demands. (An earlier
`mv_price_trends` daily-rollup matview, refreshed every cycle for no reader,
was dropped in migration 0026.)

---

## 8. API (REST)

Small surface. JSON, read-only (writes come only from the scraper).

| Method GET | Query params | Returns |
|------------|--------------|---------|
| `/api/stats/trends` | `hood`, `beds`, `window` (e.g. 90d) | time series of p25/median/p75, n per day |
| `/api/stats/neighborhoods` | — | comparison table: median_rent, median_ppsf, inventory, wow_change |
| `/api/stats/velocity` | `hood`, `beds` | days-on-market distribution, median DOM |
| `/api/stats/rent-by-beds` | `hood`, `window` | median rent + p25/p75 per beds bucket (all beds) |
| `/api/stats/inventory` | `hood` | active counts by beds |
| `/api/stats/reposts` | `window` | daily repost events |
| `/api/stats/scam-rate` | `window` | rejected/(rejected+accepted) per day, by stage |
| `/api/listings` | `hood`, `beds`, `min_price`, `max_price`, `min_sqft`, `active`, `sort`, `page` | paginated clean listings |
| `/api/meta/last-run` | — | last scrape_runs row → powers "updated N min ago" + health |
| `/api/meta/neighborhoods` | — | dropdown source (id, name) |

Query params validated via Pydantic models (bounded ge/le on every numeric
param — an out-of-range value is a 422, not an unhandled 500); consistent
pagination envelope `{data, page, total}`.

`/docs`, `/redoc`, `/openapi.json` are env-gated behind `API_DOCS` (default
off — 404 in prod). CORS is an env-configured allow-list (`CORS_ORIGINS`, no
wildcard); moot in prod where the frontend calls same-origin through the
nginx `/api` proxy.

---

## 9. Frontend

Two pages, clean enterprise feel, global filter bar (neighborhood dropdown,
beds, date window) persisted in URL query state.

**Dashboard**
- Header: "Updated N min ago" + run-health chip (ok/degraded/blocked/error) from
  `/api/meta/last-run`, plus a `stale` chip when the last run is older than 2×
  the scrape interval (dead-scraper signal, independent of `status`).
- Trend chart: median line with p25–p75 band, multi-series by beds (ECharts).
- Neighborhood comparison table: median rent, $/sqft, inventory, WoW %
  (sortable); medians null out below a 3-listing sample floor, row + true
  inventory still shown.
- Velocity: median DOM + DOM distribution, measured from the group-aware
  market start (§4 `_START` — repost groups don't reset the clock), with `n`.
- Rent by bedrooms: median rent per beds bucket with a p25–p75 range (all bed
  counts, hood + window scope), echoing the trend chart's median+band styling.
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
- **Runner entrypoints:** `migrate` (DDL: migrations + neighborhood seed, one
  shot, privileged role) is split from `once`/`serve` (DDL-free per-cycle
  path, so it can run under a least-privilege writer role once DB roles are
  split at provisioning); `serve` still self-migrates once at startup for dev
  convenience.
- **Scheduling:** APScheduler cron `*/2h` inside scraper; `coalesce=True`,
  `max_instances=1` so a slow run never overlaps.
- **Logging:** structured JSON (structlog) to stdout; one correlation id per
  scrape run. `scrape_runs` is the durable ops record.
- **Health:** dashboard surfaces last run status/age; a run marked `degraded`,
  `blocked` (repeated 403s), or `error` shows a warning chip; `stale` (no run
  in 2× the scrape interval) shows independently of `status`.
- **Secrets:** `.env` (gitignored) for `ANTHROPIC_API_KEY`, DB creds.
- **Backups:** nightly `pg_dump` to a local volume (data is unbackfillable, §11).
- **Retention:** `sfrentals.maintenance` archives listings delisted >365d ago
  into `listings_archive`/`price_history_archive` (§7); dry-run by default,
  not scheduled — run manually or via cron.

---

## 11. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Craigslist ToS prohibits scraping | Personal/educational, non-commercial, single subarea, ~1 req/2–3s, respectful backoff, abort on block, robots.txt rules + Crawl-delay honored per host (fail-open if robots.txt is unreachable). |
| IP blocking (403s) | Residential IP; sequential polite requests; exp backoff; abort-and-alert on repeated 403; run marked `blocked`. |
| HTML structure drift | Parser unit tests over saved fixture snapshots; alert on parse-rate/field-null-rate drop per run. |
| Scam false positives | Conservative high-precision rules; ambiguity → LLM, not rule-reject. Unrecoverable by design (§6). |
| `hood_raw` free-text messiness | Normalize map + PostGIS point-in-polygon backfill/validation from lat/lng. |
| No historical backfill | Trends accrue from launch day; communicated in UI (short windows early). |
| Comp bootstrap (scam price rule needs comps) | Price signal disabled until sufficient volume; language/photo signals still active. |
| LLM cost/latency creep | Only ambiguous middle hits Haiku; batch within a run; cost tracked per run. |

**Verbatim titles — fair-use decision** (documented product decision, not a
legal opinion; pending the recommended counsel review). List, map, and Gone
surfaces show only a neutral `Listing #<id>` — no title, no CL URL. The
listing **detail** page is the sole exception: it intentionally shows the
verbatim poster-written title, framed "Title from the original Craigslist
post ↗" with attribution and a link back to the source post. Kept, on
balance, as defensible fair use: titles are short, factual, and attributed;
every page on the site is `noindex` (no search-engine redistribution
surface); raw listing bodies are never served on any public surface; and
per-listing scam verdicts are never published — a hidden listing 404s
everywhere, with no exception, as a hard product invariant.

---

## 12. Roadmap

- **M1 — Ingest core:** scraper (index→diff→detail→parse), schema/migrations,
  scam gate (rules + Haiku), rejected ledger, scrape_runs.
- **M2 — Aggregates + API:** matviews, rollups, FastAPI endpoints, last-run meta.
- **M3 — Dashboard UI:** React app, trend/comparison/velocity/rent-by-beds
  charts, filters, listings table, freshness/health.
- **M4 — Lifecycle/repost polish:** delist detection tuning, repost chaining,
  scam-rate analytics.
- **Future:** map-draw geo filtering (PostGIS + ECharts maps), more subareas,
  alerting/notifications.

---

## 13. Negotiation-intelligence layer

Signals over the same clean listing corpus that show where the market favors
the renter — no opaque scores, each signal carries its own raw inputs and
sample size, and thin data renders honestly rather than faking confidence.

**Routes.**
- `/listing/:id` — per-listing detail (price timeline, market-position band,
  repost chain). Works for active *and* delisted listings: once the
  Craigslist post dies, this page is the surviving record, with a post-mortem
  banner.
- `/gone` — recently-delisted archive feed (`/listings?status=delisted`),
  carrying `delisted_at`/`final_price`/`total_cut_pct`.
- Dashboard **Negotiation Climate** section: time-to-delist, by beds and by
  neighborhood.

**Honest-data policy.** Sample size `n` shown wherever a statistic appears;
thin buckets dimmed, not dropped; a delisting is **never** reported as a
confirmed rental (a post can vanish for many reasons). Rejected (scam) listings
are never persisted, so absence of a detail page = filtered at ingest.
