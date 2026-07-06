# Pre-Launch Hardening Review — SF Rental Analytics

---

## ✅ IMPLEMENTATION STATUS (updated 2026-07-06) — ALL CODE-SIDE P0/P1/P2 SHIPPED

Every code-side finding below has been implemented, verified (491→507-test backend suite, 147→156 frontend tests, `nginx -t`, `caddy validate`, docker builds, live end-to-end smoke), and pushed to `main` across 28 commits (`599e673`…`6d841cd`). One item is deliberately deferred: the `queries.py` module split (pure maintainability, real regression risk, zero deployment value — do it in a quiet window, not before a deploy).

**P0 (10):** gate-accuracy KPI off public homepage `599e673` · nginx `proxy_cache` `16f6e95` · prompt-injection id-binding `cd18c9e` · unit-dedup headline stats `930231c` (migration 0021) · prod `POSTGRES_PASSWORD` guard `e5198a3` · single canonical scraper `8e34626` · scrape advisory lock `ef1954f` · Caddy TLS edge + real-IP `830a204` · prod-DB backups `dd2df3f` · (title-minimization spans P0/P1).

**P1 (9):** stop republishing CL titles/URLs on map/gone/cuts `74a1bcf` · accuracy disclaimer page + no-warranty footer `4f42251` · DOM survivorship/gap caveats `718ec70` + outage-inflated-delist exclusion `23c8e2f` · below-market reject exonerable+measured `7b6489e` (migration 0022) · repost bed/price false-merge guard `c786265` · map + header a11y `b344657` · echarts tree-shake `e4a761c` · dead-man's-switch heartbeats `8a27ef4` · firewall/tailscale/incident runbooks `43a30dc` · hash-locked backend deps `cb76561`.

**P2 (10):** least-privilege DB roles `ef08056` (api SELECT-only, verified) · Pacific day/week bucketing `f9fe465` (migration 0023) · matview-refresh visibility `6cbc388` (migration 0024) · synthetic-data marker+guard `ba16aa9` (migration 0025) · listing-body retention `7a85060` · nginx request limits + backend `.dockerignore` `e2ad065` · scrape-interval single-source `0a74688` · map drill-through price filter + clustering `1c25d83` (demo-font dep removed `43a8174`) · chart memoization + sort note `6d841cd`.

### Remaining before flipping public — these REQUIRE the VPS (cannot be done from the repo)
The artifacts/runbooks for all of these are turnkey in `deploy/`; the actions themselves need the provisioned box:
1. **Provision the VPS + DNS**, then `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build` with real `POSTGRES_PASSWORD` + `SFR_*_PASSWORD` + `SITE_DOMAIN`/`ACME_EMAIL` set (compose hard-fails without them).
2. **Apply `deploy/db/roles.sql` as the superuser** after the first `migrate`, and **re-apply it after any future migration that recreates a matview** (0023-style) — the writer role must own the matviews to `REFRESH` them (documented in `deploy/db/roles.sql` + the migration).
3. **Tailscale tailnet** between Mac and VPS; Postgres listens tailnet-only; **disable Tailscale key expiry on both nodes** (`deploy/tailscale/README.md`).
4. **Point the Mac launchd scraper's `DATABASE_URL` at the tailnet DB** (as the writer role), set `SCRAPE_HEARTBEAT_URL`; set `BACKUP_HEALTHCHECK_URL` on the VPS backup timer; create the two healthchecks.io checks (`deploy/monitoring.md`).
5. **Install the VPS backup systemd timer** and run one **verified restore** before trusting it (`deploy/backup/`).
6. **Firewall:** publish only Caddy 80/443; verify with `docker port` (Docker bypasses ufw — `deploy/hardening.md`).
7. Confirm the site is `noindex` (already shipped) is the intended discoverability choice for a fully-public launch.

**Verdict:** the application is deployment-ready — every code, config, data-correctness, security, a11y, legal, and operability finding is closed and verified end-to-end locally. What remains is execution of the documented provisioning runbook on the actual VPS. The original review follows unchanged for reference.

---

**Date:** 2026-07-05
**Target posture reviewed against:** small VPS, docker compose, **fully public and anonymous** (no auth), Mac→VPS scraper over a planned Tailscale tailnet.
**Method:** 8 independent read-only specialist reviews (app security, infra/deploy security, legal/ToS, UI/UX & usefulness, architecture/code quality, performance/efficiency, data & statistical correctness, operational readiness). Each was told the prior panel's shipped items (`REVIEW.md`) are done and to find only **new** gaps and regressions. The highest-impact findings below were then re-verified by hand against the code.

**Bottom line:** the *code* is in genuinely good shape — no SQL injection, no XSS sinks, clean secrets handling, disciplined data layer, strict TypeScript, 147/147 frontend tests green, a watertight no-defamation path through the scam gate, and clean OSS licensing. The blockers are almost entirely at the **seams**: deployment (no TLS, weak DB password default, no backups for the real DB, a duplicated scraper), operational blind spots (zero alerting), one scam-gate integrity hole, one performance cliff, and a handful of trust/legal regressions where a previous fix was only half-applied. **Do not launch as-is**, but nothing here is deep — most P0s are hours, not days.

---

## Cross-cutting themes (flagged by 2+ reviewers — treat as high-confidence)

| Theme | Reviewers | Consolidated fix |
|---|---|---|
| **No response caching** → DB pool exhaustion / falls over / trivial DoS | Performance (P0), App-sec (P1) | One nginx `proxy_cache` block on `/api/stats/*` — fixes both |
| **Dual scraper** with no cross-host lock | Ops (P0), Infra (P0) | Pick one architecture; make the other impossible to start |
| **CL titles/URLs re-published on surfaces the title-minimization fix missed** | Legal (P1), Architecture (P1) | Apply the `Listing #<id>` treatment to the map/geo, Gone, and cuts leaderboard |
| **Zero outbound alerting** for any failure | Ops (P1), Infra (P1) | Dead-man's-switch ping (healthchecks.io) per cycle + per backup |

---

## P0 — Do not launch without these

### 1. Production backups do not exist for the database that will actually be live
`deploy/backup/backup.sh:11` hardcodes `docker compose -f docker-compose.yml` (the **dev** stack) and is scheduled only by the Mac's `com.sfrentals.backup` LaunchAgent. The documented VPS production deploy (`README.md:110-124`) runs a *different* Postgres container the Mac's script never touches, and no doc adds a VPS-side backup step. `REVIEW.md` marks backups "✅ done" — but that's dev-DB-only.
**Impact:** VPS disk failure or a bad migration after launch = infinite RPO, total data loss.
**Fix:** provision a backup job *on the VPS* (rebased on the prod `db` container / `pg_dump -h localhost`), and verify a real `pg_restore --list` against a VPS-produced dump before calling this done. *(Ops)*

### 2. No TLS / edge-termination plan exists at all
`frontend/nginx.conf:25-26` defers TLS to "a future Caddy edge" — but there is **no Caddyfile, no compose service, no runbook** anywhere, unlike the three sibling provisioning items (`tailscale/`, `db/roles.sql`, offsite backup) which all have full runbooks.
**Impact:** a "fully public" site launches over plain HTTP. Every browser shows "Not Secure"; on-path attackers can inject/modify responses, undermining the CSP work already shipped; anonymous users get zero transport integrity.
**Fix:** stand up Caddy + automatic Let's Encrypt (a ~2-line Caddyfile) and add the matching runbook before exposing anything. *(Infra — verified: zero Caddy/TLS artifacts in repo)*

### 3. `POSTGRES_PASSWORD` silently defaults to the guessable literal `sfrentals`
`docker-compose.yml:9,43,64` → `${POSTGRES_PASSWORD:-sfrentals}`, and `POSTGRES_PASSWORD` **is not even in `.env.example`** (only `ANTHROPIC_API_KEY`/`SCAM_LLM_BACKEND`/`DATABASE_URL` are). Nothing fails loudly if it's unset.
**Impact:** a rushed VPS setup brings Postgres up with password `sfrentals`. Once the DB is tailnet-reachable (the planned write path), one over-broad tailnet ACL exposes a trivially-guessable DB.
**Fix:** add `POSTGRES_PASSWORD` to `.env.example` with a mandatory no-default placeholder, plus a startup guard that refuses to proceed if it's unset or equals the fallback. *(Infra — verified by hand)*

### 4. Two contradictory production scraper paths are both live, with no mutual exclusion
`docker-compose.prod.yml:20` clears the scraper's `profiles` gate ("prod is the sole scraper") while `deploy/tailscale/README.md` documents the *opposite* architecture (Mac launchd writes to the VPS over the tailnet) — and **both `com.sfrentals.scrape` and `com.sfrentals.backup` are loaded on the Mac right now.** There is **no `pg_advisory_lock` anywhere** in the backend; `reconcile_orphaned_runs` only cleans post-crash orphans and APScheduler's `max_instances=1` is per-process only.
**Impact:** if the operator follows the documented prod recipe *and* leaves the Mac agent running, two scrapers double-write the same DB → doubled Craigslist request volume (ban risk that voids the honest-UA legal posture), doubled LLM spend, and interleaved `scrape_runs` rows that confuse the staleness/degraded logic.
**Fix:** choose one architecture; delete/disable the losing path's compose service or LaunchAgent so it can't start by accident (don't leave both "documented as correct"). *(Ops + Infra — verified: both agents loaded, no advisory lock)*

### 5. No response caching → the DB is the failure point, and it's a no-skill DoS
Nothing sets `Cache-Control`; `frontend/nginx.conf` rate-limits by **rate** (10 r/s) but not **concurrency**, and has **no `proxy_cache`**. The Dashboard fires **9 concurrent heavy aggregate queries** per visit (`Dashboard.tsx:50-60`) against a pool of `max_size=8` (`api/app.py`) on a **0.5-vCPU api / 1.0-vCPU DB** VPS. Data only changes once per ~2h scrape cycle, yet every unique visitor recomputes everything.
**Impact:** ~8 concurrent hits to `/api/stats/negotiation` or `/api/listings` fully occupy the pool; everyone else queues then 500s. A dozen HN visitors — or one crawler — tips it over. Compounded by `/api/listings` running full-table `price_history` window scans **twice per request** (`queries.py:716-746`, once just for the count).
**Fix (cheapest decisive change in the whole review):** add an nginx `proxy_cache` on `/api/stats/*` + `/api/meta/neighborhoods*` with a 60–120s TTL and `proxy_cache_use_stale updating`. Converts "N visitors = N query bursts" into "≈1 burst per cache window." Follow up by denormalizing `prev_price`/`first_price` onto `listings` to kill the per-request full-table scans. *(Performance P0 + App-sec P1 — verified: no proxy_cache in nginx.conf)*

### 6. Cross-listing prompt injection in the `claude -p` batch scam gate
`scam/backend.py:88` concatenates up to 20 listings' **raw** title/body into one prompt delimited only by plain-text `===== LISTING {i} =====`, and `_parse` (`backend.py:168-174`) binds verdicts to listings **purely by array position** (`arr[i]`) — `cli_count_mismatch` only checks length, not identity. Anyone can post a Craigslist ad with no auth.
**Impact:** a hostile ad body can forge delimiter lines or inject instructions to desync the positional mapping — flipping its **own** verdict to `clean` (defeating the gate) or forcing a **competitor's legitimate** listing to `scam` (silently soft-hidden), directly violating the "never induce false rejects" design invariant. Unique to the `claude-cli` backend — which repo memory notes is the *preferred production path*; the per-listing API backend is immune.
**Fix:** stop trusting position. Require the model to echo a caller-supplied opaque `listing_id` per verdict and fail-open any chunk whose returned IDs don't exactly match the input set; strip/reject literal `===== LISTING` occurrences inside listing text before insertion. *(App-sec — verified: positional `arr[i]` parse, forgeable delimiter)*

### 7. Headline rent/inventory numbers double-count reposted units (and contradict the app's own "fair value")
The app has a deduped-comps basis (`comps.py`, collapses a repost group to one row) that feeds the scam gate and per-listing "vs market." But the **public headline stats don't use it**: `mv_neighborhood_stats` (`0006_hidden.sql:36-47`), `trends()`, `distribution()`, `inventory()`, `budget()` all run raw `GROUP BY`/`count(*)` over `listings`.
**Impact:** a unit reposted while active counts as multiple data points, so the neighborhood **median** and the **inventory KPI** (supposed to be *available units*) are inflated by reposting — and a listing's "12% below median" (deduped basis) can visibly disagree with the neighborhood card's headline median (raw basis) for the same bucket. For a product whose entire value is accurate rent numbers, this is a launch blocker. *(Data)*
**Fix:** route the headline stats through `comps.deduped_comps_sql` like the gate already does, or explicitly disclose "counts listings, not units."

### 8. Internal scam-filter QA telemetry is a headline KPI on the public homepage
`Dashboard.tsx:129` renders a **"Gate accuracy"** tile — "M1 5.91% · M2 0.0% · escape 36/609 · wrongful 0/142" — served live from `/api/stats/gate-accuracy`. These are the pipeline's own false-negative/false-positive rates: operator observability, not a renter-facing fact.
**Impact:** a first-time visitor can't parse it and it signals "someone's dev dashboard," undercutting the trust the (good) scam-rate disclosure right next to it is building.
**Fix:** remove it from the public KPI strip (drop the frontend query / gate it to an internal view). If gate transparency is a goal, fold one plain sentence into the scam-rate disclosure instead. *(UI/UX — verified: `label="Gate accuracy"` on the public Dashboard)*

---

## P1 — Fix before / at launch

**Legal / trust regressions (both are prior fixes that came half-undone):**
- **CL titles + direct post URLs re-published on the map.** `/api/listings/geo` (`queries.py:1044-1058`, verified) and `GeoListing` (`schemas.py:186-187`) ship `title` + `url` for every active listing; `MapView.tsx:383-392` renders the raw title as an anchor to the CL post — recreating the exact bulk-republication surface the RSS/JSON feed removal closed. Commit `2ad0eb3` fixed this on the Listings table but never on the map. **Also missed** (Architecture): `Gone.tsx:210` and `NegotiationClimate.tsx:310` still render raw `{title}` as link text. → Apply the `Listing #<id>` → `/listing/:id` treatment to all three.
- **The only accuracy/selection-bias disclaimer was deleted.** Commit `a66fb3f` removed the Methodology page/route as collateral while deleting an unrelated feature; nothing replaced it. Only a bare "Craigslist sub-market" label survives (`Dashboard.tsx:111`). → Restore the Methodology page + link, or fold the disclosure into the always-visible footer. This is the "people make renting decisions on this data" insurance, already built once.

**Statistical honesty (disclose or correct):**
- **Days-on-market is survivorship-biased.** `velocity()` and `negotiation()` compute the median only over already-delisted listings — right-censoring ignored, so typical time-on-market is understated, worse for slow segments. → Disclose "among listings that have already left the market," or use a censoring-aware estimator.
- **Scraper downtime inflates DOM.** `sweep_absent` needs 3 consecutive missed cycles before stamping `delisted_at`; a multi-day Mac outage backdates nothing, so every listing removed during the gap gets inflated days-on-market. → Backdate gap-coincident delists to the gap midpoint, or exclude them from DOM aggregates.
- **The most false-positive-prone scam rule is unmeasured and irreversible.** The ingest-time below-market auto-reject (`rules.py:188-195`, ≤25% of hood median) quarantines, is excluded from exoneration *and* from the M2 accuracy metric, and hard-deletes after 30 days — while the identical sweep-time rule *is* exonerable. A legitimately cheap unit is silently, permanently removed (upward price bias). → Give the ingest path the same exoneration check, or count it in M2.
- **Repost matching can false-merge distinct units** (`repost.py`: geohash-7 + simhash, no price/title guard), plausible for templated multi-unit property-manager posts → undercounts inventory and inherits the group's earliest start date, inflating DOM. → Add a same-cell price-plausibility guard in `match_repost_group`.

**Performance:**
- **`echarts-for-react` pulls the full echarts package** — `dist/assets/echarts-*.js` is 1.15 MB raw / 387 KB gzip, bigger than the rest of the JS combined, while only line/bar are used. → Switch to `echarts/core` + manual registration (~150–250 KB). Single-file change.
- **Sort by `vs_market`/`price_cut`/`dom`** has no supporting index (computed columns) → full sort over the CTE'd set, compounding the `/api/listings` cost above.

**Operational (all corroborated as absent):**
- **Zero outbound alerting.** Every health signal is passive (renders on the site or sits in `scrape_runs`). → Dead-man's-switch ping (healthchecks.io / cronitor free tier) at the end of each successful scrape cycle *and* backup — a *missed* ping survives total Mac/network death, unlike in-process alerting.
- **No host firewall story; Docker bypasses ufw** (`DOCKER-USER` precedence). → Document in `hardening.md` that only `web` (80/443) is ever published, with a `docker port` verify step.
- **Tailscale node keys expire (~180 d) by default** — unmentioned in the tailnet runbook, a classic unattended time bomb. → Add "disable key expiry per device" to the runbook.
- **No "site is down" incident runbook** (`maintenance.md` is retention-only). → Add container-health / restart-one-service / disk-full / VACUUM steps.
- **Backend deps aren't hash-locked** (`requirements.txt` pins direct deps only; transitive floats), unlike the frontend lockfile. → `pip-compile --generate-hashes` + `--require-hashes`.

**Accessibility (the map is the gap the prior a11y pass didn't reach):**
- **Map data is mouse-hover-only** (`MapView.tsx:204-219`) — no touch/tap, no keyboard path, canvas not focusable. Mobile users see the color ramp but not the numbers; keyboard users get nothing. → Add a tap handler mirroring the dot-click popup + a text/table fallback.
- **`DOM` / `VS MKT` column headers** use the native `title` attribute (not screen-reader/keyboard reachable) instead of the app's own accessible `InfoTip` used elsewhere. → Reuse `InfoTip`/`aria-label`.

**App-sec (launch-adjacent):**
- **Pool exhaustion** — same root cause and fix as P0 #5 (proxy_cache); additionally lower the pool checkout timeout so it fails fast (503) instead of queuing.
- **The future Caddy edge will silently break per-IP rate limiting** unless `set_real_ip_from`/`real_ip_header` trusts only Caddy — otherwise all clients collapse into one bucket (or XFF becomes spoofable). Put it on the TLS provisioning checklist.

---

## P2 — Fast-follow polish

- **Map drill-through drops the price filter** — `MapView.tsx:223-233` navigates to `/listings?hood=…&beds=…` without carrying `min_price`/`max_price` the map itself set (Budget's drill-through does carry it).
- **Day buckets are UTC, not Pacific** (`date_trunc` throughout; `db` container sets no `TZ`) — SF evening activity lands in the next calendar day, shifting daily/weekly charts up to 8h.
- **Rent-trend chart is 4 days of ±20–30% noise** — caveat exists, but consider hiding the trend card until >14 days of history.
- **`queries.py` is a 1,366-line god file** — natural section seams already exist; the codebase set the precedent by splitting `persist.py`. Refactor when convenient.
- **Scrape interval hardcoded twice** — `Layout.tsx:96` "refreshed every 2h" vs `config.py:93` (env-overridable); footer goes stale if overridden.
- **Raw listing `body` persists unredacted indefinitely** — contact-info redaction only runs before the LLM call; not publicly exposed today (no `body` in any schema), but add a retention/purge policy now the API tier is public-facing.
- **No "no warranty / not financial advice" footer line** — cheap belt-and-suspenders once the Methodology disclosure is restored.
- **Matview-refresh failures are invisible** — the freshness chip reflects scraper health, not matview health, so a stale snapshot can show under a green indicator.
- **`seed_demo --force` is one flag from mixing synthetic rows into prod** — no schema-level `is_synthetic` marker for a clean purge (only a `cl_post_id >= 9e9` / `[demo]` convention).
- **`/api/listings/geo` is unpaginated / unclustered** — fine now, add maplibre `cluster: true` before inventory scales into the thousands.
- **Chart options rebuilt every render** (`notMerge` forces full teardown) — wrap each `optionFn(data)` in `useMemo`.
- **`api` package imports from `scraper`** (one-way, no cycles) — extract shared enums/constants if the layer boundary matters.
- **`backend/` has no `.dockerignore`** — harmless today (scoped COPY), a landmine for a future `COPY . .`.
- **Local `.env` is `644`, not `600`**; nginx has no explicit `client_max_body_size`/proxy timeouts (defaults OK for a GET-only API, but make them intentional).
- **Restore drill never performed; offsite backup shipping unwired** — the same Mac disk holds both live scraper state and the only backups (single point of failure).

---

## What's genuinely solid (verified, not just claimed)

- **No injection surface:** every query parameterized; `sort`/enum params are fixed dict/`Literal` lookups; numeric params bounded; `page_size` server-fixed at 25.
- **No XSS:** no `dangerouslySetInnerHTML` anywhere; the one raw-HTML sink (map popup) escapes both title and URL correctly.
- **Scam-gate is watertight against defamation:** `hidden_at IS NULL` applied on every query incl. quarantine; hidden/scam listings 404 everywhere — no public scam-labeling surface.
- **Secrets:** `.env` gitignored and never in git history; scoped Dockerfile COPY; no `VITE_*` secrets + a prod build guard.
- **Scraper conduct:** honest UA + `From` header (live-verified), 2–3s jittered pacing, backoff, 403-streak abort, robots.txt disallows nothing it touches, only new detail pages fetched.
- **Code health:** migrations linear `0001→0020`, `runner once` DDL-free invariant holds, `tsc --noEmit` clean under `strict`, zero `any`/`ts-ignore`, 147/147 frontend tests pass, zero TODO/FIXME, the leverage/methodology feature removal left no dead code (grep-clean).
- **Licensing:** all MIT/BSD/Apache, no AGPL/copyleft risk; no trackers/cookies/accounts → visitor CCPA/GDPR surface ≈ nil.

---

## Recommended launch gate (the short list)

Do not flip public until: **backups on the VPS (1)**, **TLS edge (2)**, **DB password guard (3)**, **one scraper only (4)**, **nginx `proxy_cache` (5)**, **remove the gate-accuracy KPI (8)** are done — that's the set that is either irreversible-on-failure, exposes the box, or falls over under the first traffic. The prompt-injection fix (6) and the repost double-count (7) gate *trusting the scam gate and the numbers*, so land them before promoting the site as a reliable market tool even if the box is technically up. Everything in P1 is a same-week follow; P2 is genuine polish. Most P0s are a few hours each — this is a strong codebase with a thin, fixable launch crust.
