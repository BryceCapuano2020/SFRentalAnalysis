# Technical Debt — deliberately deferred

Items below were surfaced by the 2026-07-06 launch-readiness review and
consciously deferred, not overlooked. Each is safe to ship without; revisit
per the trigger noted.

---

## V1 — Fair-price comp fallback ladder

- **Finding:** the "Is this listing fairly priced?" comp read is blank for
  the large majority of listings because active inventory (~263 across 32
  neighborhoods × bed buckets) is below the honest 4-comp floor in most cells.
- **Why deferred:** genuine multi-day feature build, not a fix; the honest
  "not enough comps" state is acceptable to launch with.
- **Recommended approach:** an honest comp *fallback ladder* — neighborhood →
  citywide-by-beds → include recent delisted comps — with the fallback level
  shown explicitly (e.g. "vs 47 SF-wide 1BR listings — no neighborhood read
  yet"). Convert "we can't tell you" into "here's a wider, labeled read." Do
  not silently lower the comp floor. Relevant code:
  `backend/sfrentals/comps.py`, and the fair-price display in
  `frontend/src/pages/Listings.tsx`.
- **Effort:** M. **Revisit when:** active inventory grows or users report the
  blank comp read as a gap.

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

---

## Minor known gaps (low priority)

- Frontend `LastRun` type omits `rejected_regate` (present in the backend
  `LastRun` Pydantic schema) — a small frontend/backend contract gap
  surfaced while completing the mock's degraded-state fields. Harmless
  today; align the type when next touching that surface.
