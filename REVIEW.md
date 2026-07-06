# Master Improvement List

Synthesized 2026-07-03 from a 9-reviewer expert panel: visual design, UX, app security,
infra security, architecture, database, statistical methodology, frontend code, legal/ToS.
Updated 2026-07-04 after the P0 implementation wave, then again same day once the P1/P2
waves below closed out every code-side item.

Panel verdict: foundations are strong — no SQLi/XSS/IDOR, disciplined data layer, strict TS,
clean drift-free migrations, full test suites green, a genuinely good design system, and the
legal high-damage scenarios (body text, contact info, public scam labels) already designed out.
Gaps concentrated in: deployment posture, legal packaging, unattended-operation observability,
statistical disclosure, and mobile — all closed below; only VPS provisioning and two non-code
judgment calls remain.

Priority: **P0** = do not launch without · **P1** = fix before/at launch · **P2** = fast-follow polish.
`[×N]` = independently flagged by N reviewers. ✅ = done (commit).

---

## P0 — Launch blockers — ALL CODE-SIDE ITEMS DONE

### Legal packaging
1. ✅ `59ef616` **Honest bot User-Agent** — replaced the Chrome/120 spoof with
   `SFRentalAnalytics/1.0 (personal market research; contact email)` + `From:` header.
   Live-validated: first post-change scrape run fetched 132 pages `ok`, no CL block.
2. ✅ `b3f78ba` **noindex everywhere** — robots meta in index.html, `public/robots.txt`
   (Disallow: /), `X-Robots-Tag: noindex, nofollow` from nginx.
3. ✅ `691d95e` **RSS/JSON feeds removed** — the unauthenticated machine-readable CL-title
   redistribution surface (3Taps risk profile) is gone end to end (routes, queries, schemas, UI link, tests).

### Deployment security
4. ✅ `097bb0c` **Postgres not public** — compose binds `127.0.0.1:5432`, password via
   `${POSTGRES_PASSWORD:-sfrentals}`, `restart: unless-stopped` on db.
   *Remaining at provisioning:* no published DB port at all on the VPS.
5. ⏳ **Encrypt + isolate the Mac→cloud write path** — PROVISIONING-GATED (needs the VPS).
   Plan: Tailscale tailnet between Mac and VPS; Postgres listens tailnet-only; DSN `sslmode=require`.
   (Alternative: managed Postgres — Neon/Supabase — which also covers backups/TLS/roles.)
6. ⏳ **Split the single superuser DB role** — PROVISIONING-GATED. `sfr_api` (SELECT-only),
   `sfr_writer` (INSERT/UPDATE scrape tables + matview refresh), `sfr_migrate` (DDL).
   SQL sketch in the panel's infra-security report (§3).
7. ✅ `fd0301c` **Backups of unbackfillable data** — nightly `pg_dump -Fc` via
   `deploy/backup/backup.sh` (atomic temp-then-mv, 14-day prune) + `com.sfrentals.backup`
   LaunchAgent (03:30, installed + loaded); first dump verified with `pg_restore --list`.
   *Correction:* that LaunchAgent only ever covered the **dev** DB — it hardcoded
   the base `docker-compose.yml`, never the VPS's prod stack, so prod had zero
   backup coverage until `backup.sh` gained a `COMPOSE_FILES` param and a
   `sfrentals-backup.timer` systemd timer was added for the VPS (see
   `deploy/backup/systemd/`, `deploy/backup/restore.md`).
   *Remaining at provisioning:* ship dumps off-box (`deploy/backup/offsite.md`).

### Public-API survivability
8. ✅ `f3547df` + `097bb0c` **Pool + timeout + rate limit** `[×3]` — psycopg_pool
   (min 2 / max 8, 5s checkout) with `SET statement_timeout='8s'` per connection;
   nginx `limit_req` 10 r/s per IP, burst 20, on `/api/`.

### Silent-failure observability
9. ✅ `f035748` **LLM fail-open counted and surfaced** — `llm_failopen` on `scrape_runs`
   (migration 0010), tallied from both gate paths (ingest + sweep); otherwise-ok runs with
   fail-opens record status `degraded`; frontend chip renders it as a warning; sweep no longer
   stamps `llm_regated_at` on fail-open verdicts (outages re-queue next cycle, not +7d).

### Product correctness on first contact
10. ✅ `7ed147f` **Mobile card layout** `[×2]` — ≤640px Listings (and Gone) render cards with
    prominent price, beds/hood/DOM meta; table unchanged on desktop.
11. ✅ `3c05732` **Branded 404 catch-all** — `path="*"` route inside Layout reusing the
    extracted `NotFound` component; no more blank white page.
12. ✅ `8a42502` **Delist-norm credibility floor** — medians < 2 days
    (`MIN_CREDIBLE_NORM_DAYS`) were treated as absent in both the scoring model and the SQL
    mirror (agreement test extended); documentation updated.
13. ✅ `015b4a7` **Selection-bias disclosure** — added a "What this data is — and isn't"
    explanation of sampling limits; Dashboard median KPI carries a "Craigslist sub-market" note.

---

## P1 — Fix before/at launch — ALL CODE-SIDE ITEMS DONE

### Edge & delivery (one Caddy config closes 14–16)
14. ✅ `be1e5db` **Security headers + gzip + caching** `[×3]` — nginx now sends CSP
    (maplibre/echarts-safe), X-Frame-Options DENY, nosniff, Referrer-Policy, Permissions-Policy,
    gzip, and immutable Cache-Control on hashed assets (no-cache on the app shell).
    *HSTS/TLS termination still await the Caddy edge at provisioning* (see Remaining implementation
    order).
15. ✅ `98f09e0` **Close the bypass ports** — `docker-compose.prod.yml` drops `api`'s published
    `:8000` (`ports: !override []`, since compose otherwise merges list fields by concatenation).
    (5432 loopback + env creds: done earlier in `097bb0c`.)
16. ✅ `e4cb2fa` **Disable `/docs` + `/openapi.json` in prod** — env-gated behind `API_DOCS`
    (default off); enable in dev with `API_DOCS=1`.

### Legal packaging, round 2
17. ✅ `eaaba02` **Disclaimer footer + takedown contact** — footer states the tool is unofficial,
    not affiliated with/endorsed by Craigslist, keeps CL attribution, adds a removal-request
    mailto matching the scraper's public contact UA.
18. ✅ `2ad0eb3` **Minimize title republication** — Listings table/cards link via a neutral
    `Listing #<id>`, dropping the CL-title link text/tooltip; full title now shows only on the
    detail page, framed "Title from the original Craigslist post ↗" with source attribution.

### First-visit comprehension
19. ✅ `c1498b2` **Homepage framing + fix the $8,100 hero** `[×2]` — hero reframed to a one-line
    value prop + CTAs into Budget/Listings; Median rent KPI leads with its size scope
    ("all sizes" when unfiltered, else the selected beds).
20. ✅ `96523a0` **OG/meta tags** — description + Open Graph + Twitter Card tags pointing at a
    generated 1200×630 branded OG image (`public/og.png`, via `scripts/gen-og.mjs`).
21. ✅ `18b17fe` **Contextual help discoverability** — accessible `InfoTip` gives explanatory tips
    at first contact plus hover/focus explanations on the DOM/VS MKT headers.
22. ✅ `3dbc0a9` **Cross-page filter persistence + drill-through** — neighborhood-table rows,
    Budget affordability bars, and map neighborhoods navigate to a pre-filtered `/listings`
    (`?hood=&beds=&max=`).

### Statistical honesty, round 2
23. ✅ `3352a84` **Velocity DOM contradicts the site's own spec** — `velocity()` now reuses the
    shared group-aware `_START` CTE (repost groups reset the clock via
    `LEAST(posted_at, first_seen)`) instead of raw `delisted_at−first_seen`; also returns `n`.
24. ✅ `0f7068d` (neighborhood suppress) + `4600f7b` (distribution n) + `3352a84` (velocity n) +
    `c096ea1` (FE consumption) **Enforce "n everywhere"** — neighborhood medians null out below a
    3-listing floor (row + true inventory kept); `distribution()`/`velocity()` both return `n`;
    frontend renders `stale`/`n`/`comps_degenerate` across LastRun, NeighborhoodTable, and the DOM KPI.

### Unattended-operation robustness
25. ✅ `8cdac33` **Don't hold one transaction across the whole cycle** — cycle split into `_gather`
    (autocommit, network+LLM only, no writes), `_persist_cycle` (one short write tx, no network),
    and `_try_refresh_matviews` (its own connection, so a refresh failure can't roll back committed
    writes).
26. ✅ `1d73b43` **Parser drift tripwire** — per-field NULL rates (`price`/`beds`/`sqft`/`lat`/`lng`)
    recorded on `scrape_runs.null_rates` (jsonb) each cycle; a field ≥50% null and ≥0.3 above the
    prior run's baseline marks the run `degraded` and logs `parser_drift_suspected`.
27. ✅ `5a2e4a6` (backend) + `c096ea1` (FE stale chip) **Staleness → health** `[×2]` — `last-run`
    derives `stale=True` when the reference time exceeds 2× the scrape interval;
    `reconcile_orphaned_runs()` flips leftover `running` rows to `interrupted` at cycle start;
    frontend renders a distinct STALE chip.

### Performance (measured; bites at ~10k listings)
28. ✅ `8776e5f` (partial index) + `47236cd` (window-function rank) **Comp perf** — partial index
    `listings_comp_bucket (neighborhood_id, beds, price) WHERE <active+priced+not-hidden>`
    (migration 0012) serves the comp-median GROUP BY; the O(n²) price-rank self-join replaced by
    one windowed `count(...) FILTER (...) OVER (...)` pass (5k-bucket EXPLAIN: 8.16s → 17ms).
29. ✅ `4e19da0` **`market()` perf** — amenities/by_beds/repost-share folded into one
    `GROUPING SETS` pass (~11 scans → ~4); response verified byte-identical on a seeded fixture.
30. ✅ `8f10f3d` **`listings_signature` index** — rebuilt with `text_pattern_ops` (migration 0011)
    so prefix `LIKE 'geohash:%'` repost lookups index-scan instead of seq-scan.

### Frontend production hygiene
31. ✅ `9a22a3e` **Error boundary** — top-level `ErrorBoundary` in `main.tsx` (catastrophic
    backstop) + a per-route boundary around `Layout`'s `Outlet` keyed on pathname.
32. ✅ `8a47eb8` **Route-level code splitting + mock exclusion** — every page lazy-loaded via
    `React.lazy`/`Suspense`; mock client loaded through dynamic imports so it's dropped from the
    prod bundle; build fails if `VITE_MOCK` is set in a production build.
33. ✅ `b1d3873` **ESLint actually configured** — flat ESLint 9 config (typescript-eslint +
    react-hooks), 17 findings fixed to 0 errors; `.github/workflows/ci.yml` runs frontend
    (tsc/lint/test/build) and backend (postgis + pytest).
34. ✅ `e61013d` **Keyboard/AT basics** — sortable headers focusable with `role=button` +
    Enter/Space + `aria-sort`; `Chart` exposes `role=img` + `aria-label`; `Gone` rows use a router
    `Link`; number inputs get a `:focus-visible` ring.
35. ✅ `df75f6a` **Skeleton loaders** — `Skeleton` primitive (Chart/Kpi/Table/Block presets,
    shimmer honoring `prefers-reduced-motion`) wired into Dashboard, Listings/Gone tables, Budget,
    Map, and the negotiation panels.

### Maintainability
36. ✅ `055797d` **Deduplicate the comp-median SQL** — the 6-site re-spelled hood×beds median
    collapsed into `comps.py`; gate and display now share one source.

---

## P2 — Fast-follow polish — DONE except two open, non-code judgment calls

**Hardening:** ✅ `eb8390c` bound numeric query params + global exception handler (bigint-overflow
500 fixed); ✅ `57479df` bump echarts to 6.1 (XSS advisory); ✅ `872fe08` tighten CORS to
configured origins (wildcard gone, env-gated); ✅ `2c5d8bf` non-root containers, resource limits,
api/web healthchecks, digest-pinned images, capped container log size, patch cadence + `chmod 600`
key documented in `deploy/hardening.md`.

**Database tuning:** ✅ `32e9045` archive delisted rows >12 months (`sfrentals.maintenance`,
migration 0015 — manual/cron tool, not wired into the scrape cycle); ✅ `182d18c` `work_mem='16MB'`
for the API role, autovacuum_vacuum_scale_factor=0.05 on listings/price_history, and CHECK
constraints (`price > 0`, `beds >= 0`); ✅ `4600f7b` `distribution()` bucketing pushed into SQL
via `width_bucket`.

**Methodology refinements:** ✅ `30862d5` trend-composition caveat (coverage growth ≠ market
movement); ✅ `5d40369` documented the `retro` stage + synced DESIGN's CHECK to
`(rule|llm|retro)`; ✅ `5fe21ca` avg price-cut now computed per-listing (whole-lifecycle
first→last), not per drop event; ✅ `7d22fc3` demoted `room_not_apartment` from hard-reject to
LLM-ambiguous (real SF in-law/ADU stock); ✅ `1f57ace` flag degenerate comp buckets (zero price
spread) on listings + detail.

**Legal prudence:** ✅ `095cb37` strip phones/emails from bodies before LLM calls; ✅ `5b90bdc`
reduce geo precision to ~3 decimals (~110m) on served listing coords.
Still open (non-code judgment calls): host on a neutral domain rather than a name-branded one;
verify Anthropic retention terms for the CLI path.

**Visual polish:** ✅ `712bcc4` hero trend chart renders sparse (<3-point) series as points instead
of a misleading line; ✅ `6cb236f` `$/sqft` column clip fix, VS MKT/map-attribution collision fix
(OSM terms), unified "SF Rental Analytics" naming, reworded the public status chip
(Live/Updating/Partial update/Data delayed), `--faint` contrast to 4.65:1, Budget→Listings CTA;
✅ `30862d5` stronger dashboard sectioning (5 headed sections + dividers).

**Code hygiene:** ✅ `651c85d` split persist.py along seams (lifecycle/runs/scam-corpus);
✅ `3011612` promoted operational tunables into `Settings` env overrides; ✅ `8d7cf26` separated
schema bootstrap from the per-cycle `runner once` path; ✅ `f10cb58` reset matviews in the test db
fixture (fixed the order-dependent test); ✅ `684f899` typed `ApiError` instead of 404-regex
matching; ✅ `5e60310` shared `useUrlState` hook for the hand-rolled searchParams pages;
✅ `3b4e980` data-drive the filter chips.

---

## Remaining implementation order

All P1 and P2 code-side items are done (hashes above). What's left is
provisioning-gated ops work and two non-code judgment calls — nothing blocks
on further implementation:

1. **Provisioning (with the VPS):** #5 (Tailscale tailnet, `sslmode=require`), #6 (split DB
   roles — SQL kit already committed in `deploy/`, `fb00180`), the TLS-terminating Caddy edge
   (HSTS; headers/gzip/caching already live on nginx per `be1e5db`), off-box backup shipping.
   Config/ops, no code to write.
2. **Judgment calls (non-blocking):** host on a neutral domain vs. a name-branded one; verify
   Anthropic's retention terms for the CLI path.
