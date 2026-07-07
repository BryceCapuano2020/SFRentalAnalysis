# Technical Debt — deliberately deferred

Items below were surfaced by the 2026-07-06 launch-readiness review and
consciously deferred, not overlooked. Each is safe to ship without; revisit
per the trigger noted.

---

## V1 — Fair-price comp fallback ladder — IMPLEMENTED

- **Finding:** the "Is this listing fairly priced?" comp read is blank for
  the large majority of listings because active inventory (~263 across 32
  neighborhoods × bed buckets) is below the honest 4-comp floor in most cells.
- **Shipped:** `71d06f0` wires the citywide-by-beds fallback tier
  (`comps.citywide_beds_median_cte`, already trusted by the scam gate/sweep)
  into the display path — bulk listings and listing detail, plus their
  frontends — labeled as a wider, neighborhood-blind read ("SF-wide 1BR" /
  "no neighborhood read yet") rather than silently lowering the comp floor.
  The true "not enough comps at all" state (even citywide too thin) is
  preserved. Relevant code: `backend/sfrentals/comps.py`,
  `frontend/src/pages/Listings.tsx`.

---

## V3 — Official baseline beside Craigslist medians

- **Finding:** the dashboard shows Craigslist medians (e.g. a 2BR median well
  above real SF market) that mislead on the "fairly priced?" job; the
  Methodology page explains the upward skew, but the misleading big number is
  front-and-center.
- **Why deferred:** requires integrating an external open-data source (data
  pipeline + display work) — a feature build rather than a fix.
- **Recommended approach:** show an official baseline beside each Craigslist
  median — U.S. Census ACS (tables B25058 / B25064) or HUD Fair Market Rents
  — e.g. "Craigslist 2BR $7,500 · ACS SF ~$3,300 — this source skews high."
  Federal open data, low legal risk. Label ACS as a lagged baseline, not a
  live comp.
- **Effort:** M. **Revisit when:** prioritizing dashboard trust/accuracy
  improvements post-launch.
- **Still deferred (2026-07-07 review pass):** a full ACS/HUD baseline
  pipeline is a separate multi-day build; the median-skew stays disclosed on
  Methodology rather than corrected this pass.

---

## A6 — Split `queries.py`

- **Finding:** `backend/sfrentals/api/queries.py` is long (~1,600 lines) —
  it holds all analytics + listings + market + meta queries.
- **Why deferred:** long but not tangled — self-contained functions with
  hoisted shared SQL. The review's explicit guidance: split when it next
  causes a merge conflict, not urgent.
- **Recommended approach:** split by domain (e.g. listings / market /
  negotiation / meta) into a `queries/` package when a real merge conflict
  or navigation pain motivates it.
- **Effort:** S. **Revisit when:** it next causes a merge conflict or
  materially slows navigation.
- **Partial mitigation (2026-07-07):** `ad0ad84` replaced positional
  tuple-index row decoding (`_row()`/`_detail_row()`) with `dict_row`, so a
  reordered/inserted `_ROW_SELECT` column can no longer silently cross-wire
  a same-type field. That removed the sharpest reason this file's size was
  risky; the file split itself is still deferred.

---

## Minor known gaps (low priority)

- ~~Frontend `LastRun` type omits `rejected_regate`~~ — **RESOLVED** (`17e01c9`):
  added to the frontend type + mock, now surfaced as a "N re-gated" chip in
  `LastUpdated`.
