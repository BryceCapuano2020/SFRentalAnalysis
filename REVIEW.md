# Master Improvement List

Synthesized 2026-07-03 from a 9-reviewer expert panel: visual design, UX, app security,
infra security, architecture, database, statistical methodology, frontend code, legal/ToS.
Updated 2026-07-04 after the P0 implementation wave.

Panel verdict: foundations are strong — no SQLi/XSS/IDOR, disciplined data layer, strict TS,
clean drift-free migrations, full test suites green, a genuinely good design system, and the
legal high-damage scenarios (body text, contact info, public scam labels) already designed out.
Gaps concentrated in: deployment posture, legal packaging, unattended-operation observability,
statistical disclosure, and mobile.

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
   *Remaining at provisioning:* ship dumps off-box.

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
    prominent price, beds/hood/DOM meta, leverage chip; table unchanged on desktop.
11. ✅ `3c05732` **Branded 404 catch-all** — `path="*"` route inside Layout reusing the
    extracted `NotFound` component; no more blank white page.
12. ✅ `8a42502` **Leverage credibility floor** — delist-norm medians < 2 days
    (`MIN_CREDIBLE_NORM_DAYS`) are treated as absent in BOTH the Python scorer and the SQL
    mirror (agreement test extended); methodology text updated.
13. ✅ `015b4a7` **Selection-bias disclosure** — "What this data is — and isn't" section leads
    the Methodology page; Dashboard median KPI carries a "Craigslist sub-market · methodology" link.

---

## P1 — Fix before/at launch

### Edge & delivery (one Caddy config closes 14–16)
14. **TLS + security headers + gzip + caching** `[×3]` — nginx serves plain :80 with no HSTS/CSP/
    X-Frame/nosniff/Referrer-Policy, no gzip (~2.4 MB raw JS), no Cache-Control on hashed assets.
    Recommended shape: Caddy edge (auto-LetsEncrypt, headers, gzip) → web/api internal.
15. **Close the bypass ports** — `api` still publishes :8000 in parallel to the proxy; drop it in
    the prod compose. (5432 loopback + env creds: done in `097bb0c`.)
16. **Disable `/docs` + `/openapi.json` in prod** — env-gated `FastAPI(docs_url=None, ...)`.

### Legal packaging, round 2
17. **Disclaimer footer + takedown contact** — unofficial-tool notice, CL attribution, removal
    email (draft text in the legal report); optionally register a DMCA agent ($6).
18. **Minimize title republication** — tables show `Listing #id`-style links; full title only on
    detail pages with visible "from the original Craigslist post ↗" attribution; consider
    redacting titles of long-delisted rows (this site is their only surviving copy).

### First-visit comprehension
19. **Homepage framing + fix the $8,100 hero** `[×2]` — slim hero (one-line value prop + CTAs into
    Budget/Listings/Methodology); default the median KPI to 1BR or label "all sizes" loudly.
20. **OG/meta tags** — no `og:*`/`twitter:card`/description; the LinkedIn unfurl is a bare URL.
    Add tags + a branded OG image.
21. **Methodology discoverability** — add to top nav; link the scam-rate stat to
    `/methodology#scam`; "What's leverage?" popovers at first contact; spell out DOM/VS MKT headers.
22. **Cross-page filter persistence + drill-through** — hood/beds reset on every nav; neighborhood
    table rows, Budget bars, and map hoods should click through to pre-filtered `/listings`.

### Statistical honesty, round 2
23. **Velocity DOM contradicts the site's own spec** — uses raw `delisted_at−first_seen`, not the
    documented group-aware `_START` (reposts reset the clock, `posted_at` ignored). Reuse the shared CTE.
24. **Enforce "n everywhere"** — neighborhood medians render (dimmed) at n=1 and sort to the top;
    velocity KPI has no n at all. Suppress below threshold (comps discipline); return n on
    velocity/distribution.

### Unattended-operation robustness
25. **Don't hold one transaction across the whole cycle** — minutes of idle-in-transaction over a
    WAN dies on managed-PG timeouts and blocks vacuum; fetch/parse first, write in a short
    transaction; matview refresh in its own tx (its fallback `rollback()` can silently discard a cycle).
26. **Parser drift tripwire** — per-field null rates on `scrape_runs` + alert on jumps (a
    price-selector rename currently NULLs every price while runs report `ok`).
27. **Staleness → health** `[×2]` — dead scraper shows green "Healthy" forever; derive `stale`
    when last run > ~2× interval, reconcile orphaned `running` rows on cycle start, staleness
    banner in the SPA.

### Performance (measured; bites at ~10k listings)
28. **`/listings` + detail rebuild 7 citywide CTEs per request** incl. an O(n²) `pos` self-join —
    materialize per-bucket comp median/rank post-scrape + partial `(neighborhood_id, beds)` index.
29. **`market()` runs ~10 full-table percentile scans + per-amenity Python loop per hit** —
    matview-back or short-TTL cache; fold amenities into one grouped query; consider serving
    `trends` from its matview.
30. **`listings_signature` index can't serve its own `LIKE` lookups** (0 scans, seq-scan
    confirmed) — rebuild `text_pattern_ops` or drop.

### Frontend production hygiene
31. **Error boundary** — one render throw white-screens the SPA; top-level + per-route boundaries.
32. **Route-level code splitting + mock exclusion** — all pages eager (maplibre ~285 kB gz loads
    on `/`); `React.lazy` per route; dynamic-import the mock client and fail the build if
    `VITE_MOCK` is set in prod.
33. **ESLint actually configured** — `npx eslint src/` errors (no config); flat config +
    react-hooks plugin + CI.
34. **Keyboard/AT basics** — sortable headers unfocusable, charts have no aria alternative,
    `Gone.tsx` used a raw `<a>` (full reload), number inputs lose focus ring.
35. **Skeleton loaders** — replace raw "Loading…" text with layout-matched skeletons.

### Maintainability
36. **Deduplicate the comp-median SQL** — the active/priced/not-hidden hood×beds median is
    re-spelled in 6+ sites across persist/sweep/queries with "must stay consistent" comments;
    extract one shared fragment/function so gate and display can't drift.

---

## P2 — Fast-follow polish (grouped)

**Hardening:** bound numeric query params + global exception handler (bigint-overflow 500 exists);
bump echarts ≥6.1.0 (XSS advisory); tighten CORS to site origin once same-origin; non-root
containers; resource limits; api/web healthchecks; digest-pinned images; cap container log size;
patch cadence (Watchtower/cron); `chmod 600` the Mac's real key.

**Database tuning:** archive delisted rows >12 months; `work_mem` 16–32 MB for the API role +
push `distribution()` bucketing into SQL (`width_bucket`); autovacuum scale_factor ~0.05 on
listings/price_history; CHECK constraints (`price > 0`, `beds >= 0`).

**Methodology refinements:** trend-composition caveat (coverage growth ≠ market movement);
document the `retro` stage + update DESIGN's CHECK; label avg price-cut as per-event (or switch
to per-listing); demote `room_not_apartment` from hard-reject to LLM-ambiguous (real SF
in-law/ADU stock); flag degenerate comp buckets.

**Legal prudence:** strip phones/emails from bodies before LLM calls; reduce geo precision to
~3 decimals; host on a neutral domain rather than a name-branded one; verify Anthropic retention
terms for the CLI path.

**Visual polish:** hero trend chart empty-state / hide <3-point series; `$/sqft` column clip at
1440px; VS MKT mixed %/raw formatting; map badge vs OSM attribution collision (OSM terms); unify
"SF Rental Analytics" vs "SFRentals" naming; stronger dashboard sectioning; `--faint` contrast to
≥4.5:1; hide/reword the "HEALTHY" chip for the public; Budget→Listings CTA.

**Code hygiene:** split persist.py along seams (lifecycle/runs/scam-corpus); promote operational
tunables into `Settings` env overrides; separate bootstrap from the per-cycle `runner once` path;
reset matviews in test teardown (fixes the order-dependent test); typed HTTP errors instead of
404-regex; shared `useUrlState` for the hand-rolled searchParams pages; data-drive the filter chips.

---

## Remaining implementation order
1. **Provisioning (with the VPS):** #5, #6, #14–16, off-box backup shipping — Tailscale + Caddy +
   DB roles; mostly config, not code.
2. **User-facing polish:** #19–22, #31–35 — hero, OG tags, nav, filters, error boundary,
   splitting, skeletons.
3. **Legal round 2:** #17–18.
4. **Statistical honesty:** #23–24.
5. **Robustness:** #25–27.
6. **Performance + maintainability:** #28–30, #36, then P2s opportunistically.
