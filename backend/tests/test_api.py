"""API endpoint tests against the compose `db` service (auto-skipped if down).
Seeds synthetic listings/price-history/rejections/runs spanning weeks so trends,
WoW, velocity, scam-rate, price-cuts and the pagination envelope have exact
assertions."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from sfrentals.api.app import app, data_error_handler, unhandled_error_handler
from sfrentals.config import settings

pytestmark = pytest.mark.db

client = TestClient(app)

APP_TZ = ZoneInfo(settings.app_timezone)


def ts(days_ago: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days_ago)


def pacific_date(days_ago: float) -> str:
    """Day-bucket key for a `ts(days_ago)` instant: stat endpoints now bucket
    by APP_TZ calendar day, which can differ from ts()'s UTC date depending on
    time-of-day the suite runs — this is the only correct comparison."""
    return ts(days_ago).astimezone(APP_TZ).date().isoformat()


def hoods(db) -> list[int]:
    return [r[0] for r in db.execute(
        "SELECT id FROM neighborhoods ORDER BY id LIMIT 3")]


def ins(db, pid, hood, *, price=3000, beds=1, sqft=650, seen=1.0,
        delisted=None, posted=None, repost_group=None, lat=None, lng=None,
        last_seen=0.0):
    """Insert a listing with explicit lifecycle timestamps. lat/lng populate the
    generated point geom (left NULL by default). last_seen is days-ago for
    "last observed present" (defaults to now, matching normal delist timing);
    pass a larger value to simulate a scrape-outage gap between last_seen and
    delisted_at (queries.NOT_OUTAGE_INFLATED_SQL)."""
    db.execute(
        """
        INSERT INTO listings (cl_post_id, subarea, title, url, price, beds,
            baths, sqft, neighborhood_id, first_seen, last_seen, delisted_at,
            posted_at, repost_group_id, lat, lng)
        VALUES (%s, 'sfc', %s, %s, %s, %s, 1.0, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (pid, f"Listing {pid}", f"https://cl/{pid}", price, beds, sqft, hood,
         ts(seen), ts(last_seen), ts(delisted) if delisted is not None else None,
         ts(posted) if posted is not None else None, repost_group, lat, lng),
    )


def set_attrs(db, pid, attrs: dict) -> None:
    db.execute("UPDATE listings SET attrs = %s WHERE cl_post_id = %s",
               (json.dumps(attrs), pid))


def refresh_matviews() -> None:
    """Plain (non-concurrent) refresh on an autocommit conn — CONCURRENTLY
    cannot run in a transaction; plain always works and needs no prior state."""
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        c.execute("REFRESH MATERIALIZED VIEW mv_neighborhood_stats")


# --- trends ---------------------------------------------------------------

def test_trends_percentiles_beds_and_window(db):
    h = hoods(db)[0]
    # beds=1, one day, known prices → exact percentile_cont (linear interp).
    for i, price in enumerate((3000, 3200, 3400)):
        ins(db, 10 + i, h, price=price, beds=1, seen=5)
    ins(db, 20, h, price=9000, beds=2, seen=5)          # other beds
    ins(db, 30, h, price=3000, beds=1, seen=200)        # outside 90d window
    db.commit()

    r = client.get("/api/stats/trends", params={"beds": 1, "window": "90d"}).json()
    assert len(r["series"]) == 1
    s = r["series"][0]
    assert s["beds"] == 1
    assert len(s["points"]) == 1              # old listing excluded by window
    p = s["points"][0]
    assert (p["p25"], p["median"], p["p75"], p["n"]) == (3100, 3200, 3300, 3)


def test_trends_collapses_same_day_repost_group_to_one_unit(db):
    # A farm double-posting one unit the same day must contribute ONE point to
    # that day's median, not one per duplicate post.
    import uuid
    h = hoods(db)[0]
    g = uuid.uuid4()
    for i, price in enumerate((3000, 3000)):
        ins(db, 80 + i, h, price=price, beds=1, seen=5, repost_group=g)
    ins(db, 90, h, price=5000, beds=1, seen=5)          # distinct, same day
    db.commit()
    r = client.get("/api/stats/trends", params={"beds": 1}).json()
    p = r["series"][0]["points"][0]
    assert p["n"] == 2                                  # not 3
    assert p["median"] == 4000                           # median {3000, 5000}


def test_trends_all_beds_gives_series_per_bed(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=3000, beds=0, seen=2)
    ins(db, 2, h, price=3000, beds=1, seen=2)
    ins(db, 3, h, price=3000, beds=2, seen=2)
    db.commit()
    r = client.get("/api/stats/trends").json()
    assert sorted(s["beds"] for s in r["series"]) == [0, 1, 2]


def test_trends_collapses_5_plus_bucket(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=6000, beds=5, seen=2)
    ins(db, 2, h, price=8000, beds=6, seen=2)
    ins(db, 3, h, price=3000, beds=1, seen=2)
    db.commit()
    r = client.get("/api/stats/trends").json()
    series = {s["beds"]: s for s in r["series"]}
    assert sorted(series) == [1, 5]                     # 5br + 6br share bucket 5
    p = series[5]["points"][0]
    assert p["n"] == 2 and p["median"] == 7000


def _pacific_evening_utc_tomorrow() -> tuple[datetime, str]:
    """An instant at 11pm APP_TZ (Pacific) -- already tomorrow in UTC (PDT/PST
    is UTC-7/-8, so 23:00 + 7h or 8h rolls into the next UTC calendar day).
    Returns (utc_instant, expected_pacific_day_iso) for asserting a bucket
    lands on the Pacific day, not the UTC day the same instant falls in."""
    now_pacific = datetime.now(timezone.utc).astimezone(APP_TZ)
    target_pacific = now_pacific.replace(hour=23, minute=0, second=0, microsecond=0)
    if target_pacific > now_pacific:
        target_pacific -= timedelta(days=1)
    target_utc = target_pacific.astimezone(timezone.utc)
    assert target_utc.date() == target_pacific.date() + timedelta(days=1)
    return target_utc, target_pacific.date().isoformat()


def test_trends_buckets_by_pacific_day_not_utc_day(db):
    """11pm Pacific is already the next UTC day; a UTC date_trunc would shift
    this listing's bucket a day late. Must bucket on the Pacific calendar day
    an SF renter actually saw it, not the UTC day the same instant rolls into."""
    h = hoods(db)[0]
    target_utc, expected_day = _pacific_evening_utc_tomorrow()
    seen = (datetime.now(timezone.utc) - target_utc).total_seconds() / 86400
    ins(db, 900, h, price=3000, beds=1, seen=seen)
    db.commit()
    r = client.get("/api/stats/trends", params={"beds": 1}).json()
    assert [p["day"] for p in r["series"][0]["points"]] == [expected_day]


# --- neighborhoods (matview snapshot + WoW) -------------------------------

def test_neighborhood_stats_snapshot_and_wow(db):
    # 3 distinct units per weekly bucket — at NEIGHBORHOOD_WOW_MIN_SAMPLE, so
    # the delta renders. median_rent is the STANDING active-inventory median
    # over all 6 (a different, wider population than the two 3-unit WoW
    # buckets it sits beside — that's the point being fixed here).
    h = hoods(db)[1]
    for i, price in enumerate((1000, 2000, 3000)):        # last week
        ins(db, 1 + i, h, price=price, beds=1, sqft=1000, seen=10)
    for i, price in enumerate((2000, 3000, 4000)):        # this week
        ins(db, 10 + i, h, price=price, beds=1, sqft=1000, seen=3)
    db.commit()
    refresh_matviews()

    rows = client.get("/api/stats/neighborhoods").json()
    row = next(r for r in rows if r["neighborhood_id"] == h)
    assert row["inventory"] == 6
    assert row["median_rent"] == 2500          # percentile_cont(0.5) over all 6
    assert row["median_ppsf"] is not None
    assert row["n_this_week"] == 3
    assert row["n_last_week"] == 3
    assert row["wow_change"] == 0.5            # (3000-2000)/2000, deduped medians


def test_neighborhood_stats_wow_suppressed_thin_weekly_bucket(db):
    # Total active inventory is well above NEIGHBORHOOD_MIN_SAMPLE (4 >= 3),
    # so median_rent renders — but this week and last week each saw exactly
    # ONE new listing. A WoW from n=1 vs n=1 is noise regardless of how big
    # total inventory is; the gate must key on the weekly buckets, not `inv`.
    h = hoods(db)[0]
    ins(db, 60, h, price=4000, beds=1, sqft=1000, seen=30)   # outside both windows
    ins(db, 61, h, price=4200, beds=1, sqft=1000, seen=60)   # outside both windows
    ins(db, 62, h, price=2000, beds=1, sqft=1000, seen=10)   # last week, n=1
    ins(db, 63, h, price=3000, beds=1, sqft=1000, seen=3)    # this week, n=1
    db.commit()
    refresh_matviews()

    rows = client.get("/api/stats/neighborhoods").json()
    row = next(r for r in rows if r["neighborhood_id"] == h)
    assert row["inventory"] == 4
    assert row["median_rent"] is not None
    assert row["n_this_week"] == 1
    assert row["n_last_week"] == 1
    assert row["wow_change"] is None


def test_neighborhood_stats_wow_dedup_basis_repost_farm(db):
    # A repost farm flooding THIS week must not (a) skew the WoW median toward
    # its own price or (b) fake its way past the per-window sample gate by
    # having its dupes count as separate "new listings" — both counts and the
    # median must sit on the same one-row-per-physical-unit basis as
    # median_rent (comps.dedupe_units_sql).
    import uuid
    h = hoods(db)[2]
    g = uuid.uuid4()
    # last week: 3 distinct units, no farm — median 2000
    for i, price in enumerate((2000, 2000, 2000)):
        ins(db, 70 + i, h, price=price, beds=1, sqft=1000, seen=10)
    # this week: a 5-post repost farm (1 physical unit, all @ 9000) + 2
    # distinct units @ 3000 — undeduped that's 7 rows (median 9000, n=7);
    # deduped it's 3 units {9000, 3000, 3000} (median 3000, n=3).
    for i in range(5):
        ins(db, 80 + i, h, price=9000, beds=1, sqft=1000, seen=3, repost_group=g)
    ins(db, 90, h, price=3000, beds=1, sqft=1000, seen=3)
    ins(db, 91, h, price=3000, beds=1, sqft=1000, seen=3)
    db.commit()
    refresh_matviews()

    rows = client.get("/api/stats/neighborhoods").json()
    row = next(r for r in rows if r["neighborhood_id"] == h)
    assert row["n_this_week"] == 3             # farm collapsed to 1 unit, not 5
    assert row["n_last_week"] == 3
    assert row["wow_change"] == 0.5            # (3000-2000)/2000, not (9000-2000)/2000


def test_neighborhood_stats_collapses_repost_group_to_one_unit(db):
    # mv_neighborhood_stats must count UNITS: a 3-listing repost group of one
    # physical unit is ONE inventory row, priced at the group's own median —
    # not 3 rows dragging the neighborhood median toward the farm's price. Two
    # more distinct units keep deduped n=3 (at NEIGHBORHOOD_MIN_SAMPLE) so the
    # median isn't suppressed as noise.
    import uuid
    h = hoods(db)[1]
    g = uuid.uuid4()
    for i, price in enumerate((2000, 2000, 2000)):
        ins(db, 40 + i, h, price=price, beds=1, sqft=1000, seen=1, repost_group=g)
    ins(db, 50, h, price=6000, beds=1, sqft=1000, seen=1)   # distinct, ungrouped
    ins(db, 51, h, price=6000, beds=1, sqft=1000, seen=1)   # distinct, ungrouped
    db.commit()
    refresh_matviews()

    rows = client.get("/api/stats/neighborhoods").json()
    row = next(r for r in rows if r["neighborhood_id"] == h)
    assert row["inventory"] == 3                        # not 5 raw rows
    assert row["median_rent"] == 6000                    # median {2000, 6000, 6000}


def test_neighborhood_stats_suppressed_below_min_sample(db):
    # n=1, below NEIGHBORHOOD_MIN_SAMPLE (3) — medians are noise at this
    # sample size and must be null, but the row still appears with true
    # inventory so the neighborhood isn't dropped from the map/table. WoW is
    # separately suppressed here since its own per-window n (1) is thin too.
    h = hoods(db)[2]
    ins(db, 4, h, price=2500, beds=1, sqft=1000, seen=3)
    db.commit()
    refresh_matviews()

    rows = client.get("/api/stats/neighborhoods").json()
    row = next(r for r in rows if r["neighborhood_id"] == h)
    assert row["inventory"] == 1
    assert row["median_rent"] is None
    assert row["median_ppsf"] is None
    assert row["n_this_week"] == 1
    assert row["n_last_week"] == 0
    assert row["wow_change"] is None


# --- velocity -------------------------------------------------------------

def test_velocity_median_and_buckets(db):
    h = hoods(db)[0]
    for i, dom in enumerate((5, 10, 20, 40, 80)):
        ins(db, 100 + i, h, seen=130, delisted=130 - dom)
    db.commit()
    r = client.get("/api/stats/velocity").json()
    assert r["n"] == 5
    assert r["median_dom"] == 20              # middle of {5,10,20,40,80}
    counts = {b["label"]: b["count"] for b in r["distribution"]}
    assert counts == {"0-7d": 1, "8-14d": 1, "15-30d": 1,
                      "31-60d": 1, "61-90d": 1, "90d+": 0}


def test_velocity_dom_group_uses_earliest_start(db):
    import uuid
    h = hoods(db)[0]
    g = uuid.uuid4()
    # Earliest member sets the group's true market start (60d back); still active.
    ins(db, 1, h, seen=60, posted=60, repost_group=g)
    # Later repost delisted 2d ago after only 5d under this cl_post_id — naive
    # first_seen-based DOM would read ~3d; group-aware DOM must read ~58d.
    ins(db, 2, h, seen=5, posted=5, delisted=2, repost_group=g)
    db.commit()
    r = client.get("/api/stats/velocity").json()
    assert r["n"] == 1                        # only the delisted member counts
    assert r["median_dom"] == 58               # from the group's earliest start, not 3d
    counts = {b["label"]: b["count"] for b in r["distribution"]}
    assert counts["31-60d"] == 1


def test_velocity_excludes_outage_inflated_delist(db):
    """A delist stamped a normal ~detection-window after last_seen counts; one
    stamped days after last_seen (scraper-outage gap) is excluded from the
    median (queries.NOT_OUTAGE_INFLATED_SQL) -- its dom is real time-on-market
    plus unmeasured outage time, not a true days-on-market figure."""
    h = hoods(db)[0]
    # Normal: last observed ~6h before delisted_at (within the ~6h miss-limit
    # detection window at default config).
    ins(db, 300, h, seen=30, posted=30, delisted=0, last_seen=0.25)
    # Outage-inflated: last observed 5 days before delisted_at, far past the
    # 24h exclusion threshold -- the scraper was down, not the listing quiet.
    ins(db, 301, h, seen=30, posted=30, delisted=0, last_seen=5)
    db.commit()
    r = client.get("/api/stats/velocity").json()
    assert r["n"] == 1                        # outage row excluded
    assert r["median_dom"] == 30              # only the normal delist counts

    # The exclusion is aggregate-only: the outage listing's own detail page
    # still reports its full (uncorrected) days-on-market -- that's a fact
    # about this listing, not a fabricated figure.
    detail = client.get("/api/listings/301").json()
    assert detail["post_mortem"]["days_tracked"] == 30


# --- distribution ---------------------------------------------------------

def test_distribution_buckets_cover_all(db):
    h = hoods(db)[0]
    prices = [1000, 1500, 2000, 2500, 3000]
    for i, p in enumerate(prices):
        ins(db, 200 + i, h, price=p, seen=2)
    db.commit()
    r = client.get("/api/stats/distribution").json()
    assert r["n"] == len(prices)
    assert len(r["buckets"]) == 12
    assert r["buckets"][0]["min"] == 1000
    assert r["buckets"][-1]["max"] == 3000
    assert sum(b["count"] for b in r["buckets"]) == len(prices)


def test_distribution_collapses_repost_group_to_one_unit(db):
    # A repost group must contribute ONE price point to the histogram (its own
    # median), not one per row — otherwise a farm's dupes skew the bucket.
    import uuid
    h = hoods(db)[0]
    g = uuid.uuid4()
    for i, price in enumerate((1000, 1000, 1000)):
        ins(db, 200 + i, h, price=price, seen=2, repost_group=g)
    ins(db, 210, h, price=3000, seen=2)                 # distinct, ungrouped
    db.commit()
    r = client.get("/api/stats/distribution").json()
    assert r["n"] == 2                                  # not 4
    assert sum(b["count"] for b in r["buckets"]) == 2


def test_distribution_clamps_outlier_to_top_bucket(db):
    # A lone typo'd/miscategorized price ($1.5M for-sale post) must not stretch
    # the axis and flatten every real bucket. Real rents spread across the band;
    # the outlier folds into the (clamped) top bucket, counts are conserved.
    h = hoods(db)[0]
    real = [2000, 5000, 10000, 20000, 40000]
    for i, p in enumerate(real + [1_500_000]):
        ins(db, 200 + i, h, price=p, seen=2)
    db.commit()
    body = client.get("/api/stats/distribution").json()
    assert body["n"] == len(real) + 1
    r = body["buckets"]
    assert len(r) == 12
    assert r[-1]["max"] <= 50000                 # axis clamped, not 1.5M
    assert r[-1]["count"] == 1                   # outlier isolated up top
    assert sum(b["count"] for b in r) == 6       # nothing dropped
    assert sum(1 for b in r if b["count"]) >= 4  # bulk keeps its resolution


# --- inventory ------------------------------------------------------------

def test_inventory_active_by_beds(db):
    h = hoods(db)[0]
    ins(db, 1, h, beds=1, price=3000, seen=1)
    ins(db, 2, h, beds=1, price=5000, seen=1)
    ins(db, 3, h, beds=2, price=9000, seen=1)
    ins(db, 4, h, beds=2, price=1000, seen=5, delisted=1)   # delisted → excluded
    db.commit()
    r = client.get("/api/stats/inventory").json()
    assert {c["beds"]: c["count"] for c in r["counts"]} == {1: 2, 2: 1}
    assert r["median_rent"] == 5000            # median {3000, 5000, 9000}


def test_inventory_collapses_repost_group_to_one_unit(db):
    # A farm reposting one physical unit 3x must count as ONE available unit,
    # not 3 — the KPI's core "available units" claim — and its price must be
    # the group's OWN median (4000), not diluted across the raw rows.
    import uuid
    h = hoods(db)[0]
    g = uuid.uuid4()
    for i, price in enumerate((3000, 4000, 5000)):
        ins(db, 10 + i, h, beds=1, price=price, seen=1, repost_group=g)
    ins(db, 20, h, beds=1, price=6000, seen=1)          # distinct, ungrouped unit
    db.commit()
    r = client.get("/api/stats/inventory", params={"beds": 1}).json()
    assert {c["beds"]: c["count"] for c in r["counts"]} == {1: 2}   # not 4
    assert r["median_rent"] == 5000     # median of {4000 (group), 6000}, not {3000,4000,5000,6000}


def test_inventory_beds_filter_and_median(db):
    h = hoods(db)[0]
    ins(db, 1, h, beds=1, price=3000, seen=1)
    ins(db, 2, h, beds=1, price=4000, seen=1)
    ins(db, 3, h, beds=2, price=21000, seen=1)   # inflates a naive all-beds mean
    db.commit()
    r = client.get("/api/stats/inventory", params={"beds": 1}).json()
    assert {c["beds"]: c["count"] for c in r["counts"]} == {1: 2}
    assert r["median_rent"] == 3500              # true median of {3000, 4000}


def test_inventory_median_null_when_empty(db):
    db.commit()
    r = client.get("/api/stats/inventory").json()
    assert r["counts"] == [] and r["median_rent"] is None


def test_inventory_collapses_5_plus_bucket(db):
    h = hoods(db)[0]
    ins(db, 1, h, beds=5, price=8000, seen=1)
    ins(db, 2, h, beds=6, price=9000, seen=1)
    ins(db, 3, h, beds=1, price=3000, seen=1)
    db.commit()
    r = client.get("/api/stats/inventory").json()
    assert {c["beds"]: c["count"] for c in r["counts"]} == {1: 1, 5: 2}


# --- budget ---------------------------------------------------------------

def test_budget_affordability_share_and_hoods(db):
    a, b = hoods(db)[:2]
    # hood a: 3 active — two under $3500, one over.  hood b: 1 active under.
    ins(db, 1, a, price=2500, sqft=600, seen=1)
    ins(db, 2, a, price=3500, sqft=700, seen=1)      # boundary is inclusive
    ins(db, 3, a, price=5000, sqft=900, seen=1)
    ins(db, 4, b, price=3000, sqft=800, seen=1)
    ins(db, 5, a, price=1000, sqft=400, seen=9, delisted=1)  # delisted → excluded
    db.commit()

    r = client.get("/api/stats/budget", params={"max_price": 3500}).json()
    assert r["total_active"] == 4 and r["affordable"] == 3
    assert r["affordable_pct"] == 0.75
    hd = {h["neighborhood_id"]: h for h in r["neighborhoods"]}
    assert (hd[a]["affordable"], hd[a]["total"]) == (2, 3)
    assert (hd[b]["affordable"], hd[b]["total"], hd[b]["pct"]) == (1, 1, 1.0)
    # most-affordable hood leads (b at 100% before a at 66%).
    assert r["neighborhoods"][0]["neighborhood_id"] == b
    # median sqft: affordable {600,700,800}=700 vs overall {600,700,800,900}=750.
    assert r["median_sqft_affordable"] == 700 and r["median_sqft_overall"] == 750


def test_budget_demotes_thin_neighborhoods(db):
    # A well-sampled 60%-affordable hood should outrank a lone 1/1 = 100% hood.
    a, b = hoods(db)[:2]
    ins(db, 99, b, price=1000, seen=1)               # hood b: 1 listing, 100%
    for i in range(10):                              # hood a: 10, 6 under budget
        ins(db, 10 + i, a, price=2000 if i < 6 else 5000, seen=1)
    db.commit()
    r = client.get("/api/stats/budget", params={"max_price": 3500}).json()
    assert r["neighborhoods"][0]["neighborhood_id"] == a   # sampled hood leads
    assert r["neighborhoods"][-1]["neighborhood_id"] == b   # thin 100% demoted


def test_budget_beds_filter_scopes_universe(db):
    a = hoods(db)[0]
    ins(db, 1, a, price=3000, beds=1, seen=1)
    ins(db, 2, a, price=3000, beds=2, seen=1)
    ins(db, 3, a, price=4000, beds=1, seen=1)
    db.commit()
    r = client.get("/api/stats/budget",
                   params={"max_price": 3500, "beds": 1}).json()
    assert r["total_active"] == 2 and r["affordable"] == 1   # only 1-beds counted
    assert {c["beds"] for c in r["beds_mix"]} == {1}


def test_budget_collapses_repost_group_to_one_unit(db):
    # A farm reposting one affordable unit 3x must count as ONE affordable
    # unit in the universe/share, not 3.
    import uuid
    h = hoods(db)[0]
    g = uuid.uuid4()
    for i in range(3):
        ins(db, 60 + i, h, price=2000, sqft=600, seen=1, repost_group=g)
    ins(db, 70, h, price=5000, sqft=900, seen=1)        # distinct, over budget
    db.commit()
    r = client.get("/api/stats/budget", params={"max_price": 3500}).json()
    assert r["total_active"] == 2 and r["affordable"] == 1      # not 4 / 3


def test_budget_beds_mix_collapses_5_plus_bucket(db):
    a = hoods(db)[0]
    ins(db, 1, a, price=3000, beds=5, seen=1)
    ins(db, 2, a, price=3000, beds=6, seen=1)
    ins(db, 3, a, price=3000, beds=1, seen=1)
    db.commit()
    r = client.get("/api/stats/budget", params={"max_price": 3500}).json()
    assert {c["beds"]: c["count"] for c in r["beds_mix"]} == {1: 1, 5: 2}


def test_budget_requires_positive_price(db):
    assert client.get("/api/stats/budget").status_code == 422
    assert client.get("/api/stats/budget",
                      params={"max_price": 0}).status_code == 422


# --- scam-rate ------------------------------------------------------------

def test_scam_rate_per_day_and_overall(db):
    h = hoods(db)[0]
    # day -2: 2 rule + 1 llm rejected, 7 accepted → rate 3/10
    for i in range(7):
        ins(db, 300 + i, h, seen=2)
    # day -5: 1 rule rejected, 9 accepted → rate 1/10
    for i in range(9):
        ins(db, 400 + i, h, seen=5)
    for pid, stage, days in [(1, "rule", 2), (2, "rule", 2), (3, "llm", 2),
                             (4, "rule", 5)]:
        db.execute(
            "INSERT INTO rejected_listings (cl_post_id, stage, reason_code, "
            "rejected_at) VALUES (%s, %s, 'x', %s)", (pid, stage, ts(days)))
    db.commit()

    r = client.get("/api/stats/scam-rate").json()
    by_day = {p["day"]: p for p in r["points"]}
    d2 = by_day[pacific_date(2)]
    assert (d2["rejected_rule"], d2["rejected_llm"], d2["accepted"]) == (2, 1, 7)
    assert d2["scam_rate"] == 0.3
    d5 = by_day[pacific_date(5)]
    assert (d5["rejected_rule"], d5["rejected_llm"], d5["accepted"]) == (1, 0, 9)
    assert d5["scam_rate"] == 0.1
    assert r["overall_rate"] == 0.2           # 4 / 20


def test_scam_rate_buckets_rejected_at_by_pacific_day(db):
    """scam_rate day-buckets a different column (rejected_at) than trends'
    first_seen -- same boundary check, different call-site."""
    target_utc, expected_day = _pacific_evening_utc_tomorrow()
    db.execute(
        "INSERT INTO rejected_listings (cl_post_id, stage, reason_code, "
        "rejected_at) VALUES (999, 'rule', 'x', %s)", (target_utc,))
    db.commit()
    r = client.get("/api/stats/scam-rate").json()
    by_day = {p["day"]: p for p in r["points"]}
    assert by_day[expected_day]["rejected_rule"] == 1


# --- scam-reasons (content-free reason_code aggregate) ----------------------

def test_scam_reasons_ranked_by_count(db):
    for pid, reason in [(1, "below_market_scam"), (2, "below_market_scam"),
                        (3, "wire_fraud"), (4, "below_market_scam"),
                        (5, "wire_fraud"), (6, "no_showing")]:
        db.execute(
            "INSERT INTO rejected_listings (cl_post_id, stage, reason_code) "
            "VALUES (%s, 'rule', %s)", (pid, reason))
    db.commit()

    r = client.get("/api/stats/scam-reasons").json()["reasons"]
    assert r == [
        {"reason_code": "below_market_scam", "count": 3},
        {"reason_code": "wire_fraud", "count": 2},
        {"reason_code": "no_showing", "count": 1},
    ]


def test_scam_reasons_window_scopes_to_rejected_at(db):
    db.execute(
        "INSERT INTO rejected_listings (cl_post_id, stage, reason_code, "
        "rejected_at) VALUES (1, 'rule', 'x', %s)", (ts(2),))
    db.execute(
        "INSERT INTO rejected_listings (cl_post_id, stage, reason_code, "
        "rejected_at) VALUES (2, 'rule', 'x', %s)", (ts(40),))
    db.commit()

    assert client.get("/api/stats/scam-reasons",
                       params={"window": "30d"}).json()["reasons"] == [
        {"reason_code": "x", "count": 1}]
    assert client.get("/api/stats/scam-reasons").json()["reasons"] == [
        {"reason_code": "x", "count": 2}]


def test_scam_reasons_empty_when_no_rejections(db):
    assert client.get("/api/stats/scam-reasons").json()["reasons"] == []


# --- gate-accuracy ----------------------------------------------------------

def test_gate_accuracy_m1_escape_rate(db):
    h = hoods(db)[0]
    for i in range(8):
        ins(db, 500 + i, h, seen=2)  # accepted, never hidden
    for i in range(2):
        ins(db, 510 + i, h, seen=2)
        db.execute(
            "UPDATE listings SET hidden_at = now() - interval '1 day', "
            "hidden_reason = 'cl_flagged' WHERE cl_post_id = %s", (510 + i,))
    db.commit()

    r = client.get("/api/stats/gate-accuracy").json()
    assert r["m1_accepted"] == 8            # hidden_at IS NULL, in-window (scam_rate's "accepted")
    assert r["m1_flagged_after_accept"] == 2  # CL confirmed our miss
    assert r["m1_escape_rate"] == 0.25


def test_gate_accuracy_m2_wrongful_hide_rate(db):
    h = hoods(db)[0]

    def hide(pid, reason, hidden_days_ago, outcome=None, rechecked_days_ago=None):
        ins(db, pid, h, seen=hidden_days_ago)
        db.execute(
            "UPDATE listings SET hidden_at = now() - make_interval(days => %s), "
            "hidden_reason = %s WHERE cl_post_id = %s",
            (hidden_days_ago, reason, pid))
        if outcome is not None:
            db.execute(
                "UPDATE listings SET hidden_recheck_outcome = %s, "
                "hidden_rechecked_at = now() - make_interval(days => %s) "
                "WHERE cl_post_id = %s",
                (outcome, rechecked_days_ago, pid))

    hide(600, "below_market_scam", 20, outcome="expired")                     # organic delist → proven legit
    hide(601, "below_market_scam", 20, outcome="deleted")                     # organic delist → proven legit
    hide(602, "below_market_scam", 50, outcome="live", rechecked_days_ago=5)  # live 45d after hide → proven legit
    hide(603, "below_market_scam", 20, outcome="live", rechecked_days_ago=19)  # live 1d after hide → not proven
    hide(604, "below_market_scam", 20)                                        # never rechecked → not proven
    hide(605, "cl_flagged", 20)                                               # excluded: not a wrongful-hide candidate
    db.commit()

    r = client.get("/api/stats/gate-accuracy", params={"days": 100}).json()
    assert r["m2_hidden_non_flagged"] == 5   # 600-604 (605's cl_flagged reason excludes it)
    assert r["m2_proven_legit"] == 3         # 600, 601, 602
    assert r["m2_wrongful_hide_rate"] == 0.6


def test_gate_accuracy_days_param_scopes_window(db):
    h = hoods(db)[0]
    ins(db, 700, h, seen=2)
    db.execute(
        "UPDATE listings SET hidden_at = now() - interval '40 days', "
        "hidden_reason = 'below_market_scam' WHERE cl_post_id = 700")
    db.commit()
    assert client.get(
        "/api/stats/gate-accuracy", params={"days": 30}).json()["m2_hidden_non_flagged"] == 0
    assert client.get(
        "/api/stats/gate-accuracy", params={"days": 60}).json()["m2_hidden_non_flagged"] == 1


# --- quarantine (DESIGN §6 bounded reversal) --------------------------------

def test_scam_rate_counts_quarantine_as_rejected_not_accepted(db):
    h = hoods(db)[0]
    ins(db, 1, h, seen=1)
    db.execute(
        "UPDATE listings SET hidden_at = now(), "
        "hidden_reason = 'quarantine:implausible_price' WHERE cl_post_id = 1")
    db.execute(
        "INSERT INTO rejected_listings (cl_post_id, stage, reason_code) "
        "VALUES (1, 'rule', 'implausible_price')")
    db.commit()
    r = client.get("/api/stats/scam-rate").json()
    # accepted's hidden_at IS NULL predicate already excludes it; the ledger
    # row (written exactly as any rule reject's) is the only place it counts.
    assert r["overall_rate"] == 1.0


def test_gate_accuracy_m2_excludes_quarantine_rows(db):
    h = hoods(db)[0]
    ins(db, 1, h, seen=1)
    db.execute(
        "UPDATE listings SET hidden_at = now() - interval '1 day', "
        "hidden_reason = 'quarantine:implausible_price' WHERE cl_post_id = 1")
    db.commit()
    r = client.get("/api/stats/gate-accuracy", params={"days": 100}).json()
    # Ingest-reject audit data must not muddy M2's sweep-hide FP read.
    assert r["m2_hidden_non_flagged"] == 0
    assert r["m2_proven_legit"] == 0


# --- price-cuts -----------------------------------------------------------

def test_price_cuts_reposts_and_avg(db):
    import uuid
    h = hoods(db)[0]
    grp = uuid.uuid4()
    ins(db, 1, h, seen=10, delisted=6, repost_group=grp)     # original
    ins(db, 2, h, seen=3, repost_group=grp)                  # relist (event day -3)
    # one price cut per listing observed day -3: 10% and 20% whole-lifecycle
    for pid, drops in [(1, [(3000, 8), (2700, 3)]), (2, [(1000, 8), (800, 3)])]:
        for price, days in drops:
            db.execute(
                "INSERT INTO price_history (cl_post_id, price, observed_at) "
                "VALUES (%s, %s, %s)", (pid, price, ts(days)))
    db.commit()

    r = client.get("/api/stats/price-cuts").json()
    ev = {e["day"]: e for e in r["events"]}
    day3 = pacific_date(3)
    assert ev[day3]["reposts"] == 1
    assert ev[day3]["price_cuts"] == 2
    # each listing has exactly one cut event here, so per-listing == per-event
    assert r["avg_cut_pct"] == 15.0           # mean(10, 20)


def test_price_cuts_avg_is_per_listing_not_per_event(db):
    """A listing cut twice must contribute ONE value (its whole-lifecycle
    first->last drop), not one value per drop event — else choppy repricers
    over-weight the mean."""
    h = hoods(db)[0]
    ins(db, 1, h, seen=10)   # cut twice: 100 -> 90 -> 80 (two events, 20% lifecycle)
    ins(db, 2, h, seen=10)   # cut once: 200 -> 150 (25% lifecycle)
    for pid, drops in [(1, [(100, 10), (90, 8), (80, 5)]),
                        (2, [(200, 10), (150, 5)])]:
        for price, days in drops:
            db.execute(
                "INSERT INTO price_history (cl_post_id, price, observed_at) "
                "VALUES (%s, %s, %s)", (pid, price, ts(days)))
    db.commit()

    r = client.get("/api/stats/price-cuts").json()
    # per-listing: mean(20, 25) = 22.5 -- NOT mean(10, 11.11, 25) = 15.4, which
    # is what the old per-event average would have produced for listing 1's
    # two drop events plus listing 2's one.
    assert r["avg_cut_pct"] == 22.5


def test_price_cuts_excludes_hidden_listing(db):
    """A soft-hidden (scam-suspect) listing's price cut must not leak into
    the public price-cuts stats -- neither the daily events series nor the
    per-listing average (queries.price_cuts, mirrors market()'s hidden_at
    exclusion)."""
    h = hoods(db)[0]
    ins(db, 1, h, seen=10)   # visible: 30% lifecycle cut, counted
    ins(db, 2, h, seen=10)   # hidden: 50% lifecycle cut, must be excluded
    for pid, drops in [(1, [(100, 8), (70, 3)]), (2, [(200, 8), (100, 3)])]:
        for price, days in drops:
            db.execute(
                "INSERT INTO price_history (cl_post_id, price, observed_at) "
                "VALUES (%s, %s, %s)", (pid, price, ts(days)))
    db.execute(
        "UPDATE listings SET hidden_at = now() - interval '1 day', "
        "hidden_reason = 'below_market_scam' WHERE cl_post_id = 2")
    db.commit()

    r = client.get("/api/stats/price-cuts").json()
    ev = {e["day"]: e for e in r["events"]}
    day3 = pacific_date(3)
    assert ev[day3]["price_cuts"] == 1     # only listing 1's cut counted
    assert r["avg_cut_pct"] == 30.0        # hidden listing's 50% drop excluded


# --- listings envelope ----------------------------------------------------

def test_listings_pagination_and_flatten(db):
    h = hoods(db)[0]
    for i in range(30):
        ins(db, 500 + i, h, price=2000 + i, seen=1)
    db.commit()
    r = client.get("/api/listings").json()
    assert r["total"] == 30 and r["page"] == 1 and len(r["data"]) == 25
    row = r["data"][0]
    assert row["neighborhood"] is not None          # flattened name
    assert isinstance(row["days_on_market"], int)
    r2 = client.get("/api/listings", params={"page": 2}).json()
    assert len(r2["data"]) == 5


def test_listings_bulk_list_omits_title_and_url(db):
    # Bulk list feed: no CL title/url republished at scale (litigation-risk
    # pattern — see the /listings/geo precedent). The detail endpoint for the
    # same listing keeps both (attribution, one fetch at a time).
    h = hoods(db)[0]
    ins(db, 600, h, price=3000, beds=1, seen=1)
    ins(db, 601, h, price=3200, beds=1, seen=2, delisted=1)
    db.commit()
    for status in ("active", "delisted", "all"):
        rows = client.get(
            "/api/listings", params={"status": status}).json()["data"]
        assert rows
        for row in rows:
            assert "title" not in row and "url" not in row

    detail = client.get("/api/listings/600").json()["listing"]
    assert detail["title"] == "Listing 600" and detail["url"] == "https://cl/600"


def test_listings_sort_and_filters(db):
    h = hoods(db)
    ins(db, 1, h[0], price=2000, beds=1, sqft=500, seen=1)
    ins(db, 2, h[0], price=5000, beds=2, sqft=900, seen=1)
    ins(db, 3, h[1], price=3000, beds=1, sqft=700, seen=5, delisted=1)
    db.commit()

    # status=all sees every row (incl. the delisted one) in price order.
    desc = client.get(
        "/api/listings", params={"sort": "-price", "status": "all"}).json()["data"]
    assert [d["price"] for d in desc] == [5000, 3000, 2000]

    # Default (no status) is default-deny: only the two active rows.
    active = client.get("/api/listings").json()
    assert active["total"] == 2

    byhood = client.get(
        "/api/listings", params={"hood": h[1], "status": "all"}).json()
    assert byhood["total"] == 1 and byhood["data"][0]["cl_post_id"] == 3

    priced = client.get(
        "/api/listings",
        params={"min_price": 2500, "max_price": 4000, "status": "all"}).json()
    assert priced["total"] == 1 and priced["data"][0]["cl_post_id"] == 3


def test_listings_row_fields_not_cross_wired(db):
    # Regression guard for the _ROW_SELECT decoder: beds/sqft are both ints,
    # so a positional swap in _row()/_detail_row() wouldn't raise a type error
    # — it would silently mislabel data. Assert each column lands on its own
    # meaning, not another same-typed column's.
    h = hoods(db)[0]
    ins(db, 1, h, price=2222, beds=3, sqft=444, seen=1)
    ins(db, 2, h, price=5555, beds=1, sqft=777, seen=1)
    db.commit()

    rows = {d["cl_post_id"]: d for d in client.get(
        "/api/listings", params={"status": "all"}).json()["data"]}
    assert (rows[1]["price"], rows[1]["beds"], rows[1]["sqft"]) == (2222, 3, 444)
    assert (rows[2]["price"], rows[2]["beds"], rows[2]["sqft"]) == (5555, 1, 777)

    detail = client.get("/api/listings/1").json()["listing"]
    assert (detail["price"], detail["beds"], detail["sqft"]) == (2222, 3, 444)


def test_listings_beds_filter_matches_5_plus_bucket(db):
    h = hoods(db)[0]
    ins(db, 1, h, beds=4, price=4000, seen=1)
    ins(db, 2, h, beds=5, price=5000, seen=1)
    ins(db, 3, h, beds=6, price=6000, seen=1)
    ins(db, 4, h, beds=7, price=7000, seen=1)
    db.commit()

    exact = client.get("/api/listings", params={"beds": 4, "status": "all"}).json()
    assert {d["cl_post_id"] for d in exact["data"]} == {1}

    bucket = client.get("/api/listings", params={"beds": 5, "status": "all"}).json()
    assert {d["cl_post_id"] for d in bucket["data"]} == {2, 3, 4}


def test_listings_first_seen_hours_window(db):
    h = hoods(db)[0]
    ins(db, 1, h, seen=0.2)                       # ~5h ago → within 24h
    ins(db, 2, h, seen=0.9)                       # ~22h ago → within 24h
    ins(db, 3, h, seen=2)                         # 2d ago → excluded
    db.commit()
    r = client.get("/api/listings", params={"first_seen_hours": 24}).json()
    assert {d["cl_post_id"] for d in r["data"]} == {1, 2}
    assert client.get(
        "/api/listings", params={"first_seen_hours": 0}).status_code == 422


def test_listings_min_dom_window_and_sort(db):
    # DOM = now - first_seen for actives; boundary is the displayed rounded day.
    h = hoods(db)[0]
    ins(db, 1, h, seen=29)                        # ~29d → below the 30 cutoff
    ins(db, 2, h, seen=30)                        # ~30d → boundary, inclusive
    ins(db, 3, h, seen=31)                        # ~31d → above
    ins(db, 4, h, seen=60, delisted=1)            # frozen DOM 59 but delisted → out
    db.commit()

    r = client.get("/api/listings", params={"min_dom": 30}).json()
    assert {d["cl_post_id"] for d in r["data"]} == {2, 3}   # active + DOM >= 30

    asc = client.get("/api/listings", params={"sort": "dom"}).json()["data"]
    doms = [d["days_on_market"] for d in asc]
    assert doms == sorted(doms)                    # ascending, nulls last
    assert client.get("/api/listings",
                      params={"min_dom": 0}).status_code == 422


def test_listings_dom_uses_posted_at(db):
    # Scraper is new (first_seen ~1d) but the post is 30d old — DOM, the sort and
    # the min_dom chip must reflect the Craigslist post date, not the scrape date.
    h = hoods(db)[0]
    ins(db, 1, h, seen=1, posted=30)               # posted 30d ago
    ins(db, 2, h, seen=1)                           # no posted_at → DOM from first_seen
    db.commit()
    rows = {r["cl_post_id"]: r for r in client.get("/api/listings").json()["data"]}
    assert rows[1]["days_on_market"] == 30 and rows[2]["days_on_market"] == 1
    r = client.get("/api/listings", params={"min_dom": 30}).json()
    assert {d["cl_post_id"] for d in r["data"]} == {1}


def test_listings_dom_group_uses_earliest_posted_at(db):
    import uuid
    h = hoods(db)[0]
    g = uuid.uuid4()
    # Concurrent members; the group's oldest post is 40d back → both rows report
    # the group's true time on market.
    ins(db, 1, h, seen=5, posted=40, repost_group=g)
    ins(db, 2, h, seen=2, posted=3, repost_group=g)
    db.commit()
    rows = {r["cl_post_id"]: r for r in client.get("/api/listings").json()["data"]}
    assert rows[1]["days_on_market"] == 40 and rows[2]["days_on_market"] == 40
    assert rows[1]["group_first_seen"].startswith(ts(40).date().isoformat())
    assert rows[2]["group_first_seen"].startswith(ts(40).date().isoformat())


def test_listings_rejects_bad_sort(db):
    assert client.get("/api/listings", params={"sort": "bogus"}).status_code == 422


# --- fair-price gauge (vs_market) -----------------------------------------

def test_listings_vs_market_exact_math(db):
    # The comp median is over ALL active hood x beds listings (subject included),
    # matching persist.comp_median's hood tier. beds=1: {2000,2400,3000,3000,
    # 3000,4000} → median 3000. The 2400 listing is exactly 20% below.
    a = hoods(db)[0]
    for i, p in enumerate((2000, 3000, 3000, 3000, 4000)):
        ins(db, 10 + i, a, price=p, beds=1, seen=1)
    ins(db, 99, a, price=2400, beds=1, seen=1)
    db.commit()
    rows = {r["cl_post_id"]: r
            for r in client.get("/api/listings").json()["data"]}
    assert rows[99]["vs_market"] == -0.2
    assert rows[99]["comp_count"] == 6          # 5 seeded + the 2400 subject
    assert rows[10]["vs_market"] == round(2000 / 3000 - 1, 4)
    # healthy spread (2000..4000) → not degenerate.
    assert rows[99]["comps_degenerate"] is False


def test_listings_comps_degenerate_zero_spread(db):
    # 5 comps, all priced 3000: n=5 clears COMP_MIN_SAMPLE (4) so vs_market/
    # comp_count still compute, but min==max means the rank is meaningless —
    # flagged rather than suppressed.
    a = hoods(db)[0]
    for i in range(5):
        ins(db, 10 + i, a, price=3000, beds=1, seen=1)
    db.commit()
    rows = {r["cl_post_id"]: r
            for r in client.get("/api/listings").json()["data"]}
    assert rows[10]["comp_count"] == 5 and rows[10]["vs_market"] == 0.0
    assert all(r["comps_degenerate"] for r in rows.values())


def test_listings_vs_market_null_when_thin_or_absent(db):
    # 3 comps in a bucket is below COMP_MIN_SAMPLE (4) → vs_market null. Also
    # below COMP_CITYWIDE_MIN_SAMPLE (8) citywide, so the fallback tier can't
    # rescue it either — the true "not enough comps at all" state.
    a, b = hoods(db)[:2]
    for i, p in enumerate((3000, 3100, 3200)):
        ins(db, 10 + i, a, price=p, beds=1, seen=1)
    ins(db, 50, b, price=3000, beds=2, seen=1)   # lone bucket → null too
    db.commit()
    rows = {r["cl_post_id"]: r
            for r in client.get("/api/listings").json()["data"]}
    assert all(rows[i]["vs_market"] is None and rows[i]["comp_count"] is None
               and rows[i]["comps_degenerate"] is True
               and rows[i]["vs_market_citywide"] is False
               for i in (10, 11, 12, 50))


def test_listings_vs_market_citywide_fallback(db):
    # Hood a's beds=3 bucket is thin (3 < COMP_MIN_SAMPLE=4), but the citywide
    # beds=3 bucket spans 9 comps across 3 hoods (>= COMP_CITYWIDE_MIN_SAMPLE=8)
    # — the V1 fallback ladder should rescue vs_market/comp_count off that
    # wider tier instead of leaving it null, and label it as such.
    a, b, c = hoods(db)[:3]
    prices = {1: 2000, 2: 2100, 3: 2200,      # hood a (thin: n=3)
              10: 2300, 11: 2400, 12: 2500,   # hood b
              20: 2600, 21: 2700, 22: 2800}   # hood c
    for pid, hood in ((1, a), (2, a), (3, a), (10, b), (11, b), (12, b),
                      (20, c), (21, c), (22, c)):
        ins(db, pid, hood, price=prices[pid], beds=3, seen=1)
    db.commit()
    rows = {r["cl_post_id"]: r
            for r in client.get("/api/listings").json()["data"]}
    # citywide median over the 9 sorted prices (2000..2800) is 2400.
    assert rows[1]["comp_count"] == 9
    assert rows[1]["vs_market"] == round(2000 / 2400 - 1, 4)
    assert rows[1]["vs_market_citywide"] is True
    assert rows[1]["comps_degenerate"] is False       # 2000..2800 spread


def test_listings_vs_market_sort(db):
    # 7 active comps, median = 4th value = 3000; vs_market is a neutral
    # sortable stat (no "good value" filter/endorsement over it).
    a = hoods(db)[0]
    prices = {1: 2000, 2: 2700, 3: 2701, 4: 3000, 5: 3000, 6: 3000, 7: 3000}
    for pid, p in prices.items():
        ins(db, pid, a, price=p, beds=1, seen=1)
    db.commit()

    asc = client.get("/api/listings", params={"sort": "vs_market"}).json()["data"]
    vs = [r["vs_market"] for r in asc]
    assert vs == sorted(vs)                     # ascending, cheapest-vs-market first


# --- listings price_cut (motivated-landlord signal) -----------------------

def ph(db, pid, *drops):
    """Seed price_history rows: drops = (price, days_ago) in cycle order."""
    for price, days in drops:
        db.execute(
            "INSERT INTO price_history (cl_post_id, price, observed_at) "
            "VALUES (%s, %s, %s)", (pid, price, ts(days)))


def test_listings_price_cut_latest_decrease_wins(db):
    a = hoods(db)[0]
    for pid in range(1, 6):
        ins(db, pid, a, beds=1, seen=12)
    ph(db, 1, (3000, 8), (2850, 3))               # plain cut: -150 (-5%)
    ph(db, 2, (3000, 10), (3500, 6), (3300, 2))   # raise-then-cut: -200 wins
    ph(db, 3, (3000, 5), (3000, 2))               # no change → null
    ph(db, 4, (2700, 6), (3000, 2))               # cut-then-raise: raise → null
    # pid 5: no history at all → null
    db.commit()

    rows = {r["cl_post_id"]: r
            for r in client.get("/api/listings").json()["data"]}
    c1 = rows[1]["price_cut"]
    assert c1 is not None and c1["amount"] == -150 and c1["pct"] == -0.05
    assert c1["since"].startswith(ts(3).date().isoformat())
    c2 = rows[2]["price_cut"]
    assert c2["amount"] == -200 and c2["pct"] == -0.0571   # 200/3500 most recent
    assert rows[3]["price_cut"] is None
    assert rows[4]["price_cut"] is None                    # last move was a raise
    assert rows[5]["price_cut"] is None                    # no history


def test_listings_has_price_cut_filter_and_sort(db):
    a = hoods(db)[0]
    for pid in range(1, 4):
        ins(db, pid, a, beds=1, seen=12)
    ph(db, 1, (3000, 8), (2850, 3))               # cut -5%
    ph(db, 2, (4000, 8), (3600, 3))               # cut -10% (bigger)
    ph(db, 3, (3000, 5), (3000, 2))               # no cut
    db.commit()

    cut = client.get("/api/listings", params={"has_price_cut": "true"}).json()
    assert cut["total"] == 2
    assert {r["cl_post_id"] for r in cut["data"]} == {1, 2}

    # sort ascending by cut pct → biggest % drop first; non-cut rows land last.
    asc = client.get("/api/listings", params={"sort": "price_cut"}).json()["data"]
    assert [r["cl_post_id"] for r in asc[:2]] == [2, 1]    # -10% before -5%
    assert asc[-1]["cl_post_id"] == 3 and asc[-1]["price_cut"] is None


# --- listings() CTE gating (comps/city/cuts skipped unless actually used) --

def test_listings_default_matches_explicit_posted_sort(db):
    """queries._filter_ctes/_filter_joins skip the comps/city/cuts full-table
    passes for the count + id-resolution stage unless a cut/comp filter or
    sort is active. The no-sort default and an explicit sort=posted request
    both take that skip path (default_order vs. the `if sort` branch) --
    assert they return the exact same page, and that price_cut is still
    correctly decorated onto the row even though the gated stage never built
    a cuts CTE (row decoration -- _page_ctes -- always includes it)."""
    a = hoods(db)[0]
    for pid in range(1, 4):
        ins(db, pid, a, price=2000 + pid * 100, beds=1, seen=pid)
    ph(db, 1, (3000, 8), (2850, 3))
    db.commit()

    default = client.get("/api/listings").json()
    explicit = client.get("/api/listings", params={"sort": "posted"}).json()
    assert default == explicit
    assert default["total"] == 3
    row1 = next(r for r in default["data"] if r["cl_post_id"] == 1)
    assert row1["price_cut"]["amount"] == -150


def test_listings_has_price_cut_filter_gates_cuts_in_regardless_of_sort(db):
    """needs_cuts must trigger off the has_price_cut FILTER on its own -- not
    only off sort=price_cut -- so an unrelated sort (price) must not skip the
    cuts CTE the filter itself depends on."""
    a = hoods(db)[0]
    for pid in range(1, 4):
        ins(db, pid, a, price=1000 * pid, beds=1, seen=1)
    ph(db, 1, (3000, 8), (2850, 3))    # cut
    ph(db, 2, (4000, 8), (3600, 3))    # cut
    # pid 3: no history -> no cut, excluded
    db.commit()

    r = client.get(
        "/api/listings", params={"has_price_cut": "true", "sort": "-price"}
    ).json()
    assert r["total"] == 2
    assert [row["cl_post_id"] for row in r["data"]] == [2, 1]   # price desc


def test_listings_vs_market_sort_gates_comps_in_with_unrelated_filter(db):
    """needs_comp must trigger off sort=vs_market even alongside a filter
    (min_price) that never itself touches comps/city."""
    a = hoods(db)[0]
    prices = {1: 2000, 2: 2700, 3: 2701, 4: 3000, 5: 3000, 6: 3000, 7: 3000}
    for pid, p in prices.items():
        ins(db, pid, a, price=p, beds=1, seen=1)
    db.commit()

    asc = client.get(
        "/api/listings", params={"sort": "vs_market", "min_price": 0}
    ).json()["data"]
    vs = [r["vs_market"] for r in asc]
    assert vs == sorted(vs)


# --- listings reposts (problem-unit / bait-pricing signal) ----------------

def test_listings_repost_count_and_group_first_seen(db):
    import uuid
    a = hoods(db)[0]
    g3, g2 = uuid.uuid4(), uuid.uuid4()
    # chain of 3 (all active): first_seen 20/12/5d ago.
    ins(db, 1, a, seen=20, repost_group=g3)
    ins(db, 2, a, seen=12, repost_group=g3)
    ins(db, 3, a, seen=5, repost_group=g3)
    ins(db, 4, a, seen=8)                                 # ungrouped
    # chain of 2, one member delisted — count must include the delisted member.
    ins(db, 5, a, seen=30, delisted=10, repost_group=g2)
    ins(db, 6, a, seen=6, repost_group=g2)
    db.commit()

    # status=all so the delisted group member (id 5) is visible for the count check.
    rows = {r["cl_post_id"]: r
            for r in client.get("/api/listings", params={"status": "all"}).json()["data"]}
    assert rows[1]["repost_count"] == 3 and rows[3]["repost_count"] == 3
    assert rows[4]["repost_count"] == 1                   # ungrouped = 1
    assert rows[5]["repost_count"] == 2 and rows[6]["repost_count"] == 2
    # group_first_seen = earliest first_seen in the group (delisted member counts).
    assert rows[3]["group_first_seen"].startswith(ts(20).date().isoformat())
    assert rows[6]["group_first_seen"].startswith(ts(30).date().isoformat())
    # ungrouped: group_first_seen falls back to the row's own first_seen.
    assert rows[4]["group_first_seen"].startswith(ts(8).date().isoformat())


def test_listings_repost_count_split_by_beds_within_group(db):
    """Finding D2: a drifted repost_group_id whose members disagree on beds
    (matcher-era NULL-beds bridge, now fixed at write time — see repost.py)
    must not blend repost_count/group_first_seen across the two physical
    units; each beds partition rolls up on its own (queries._GROUP_JOIN)."""
    import uuid
    a = hoods(db)[0]
    g = uuid.uuid4()
    ins(db, 1, a, beds=1, seen=20, repost_group=g)
    ins(db, 2, a, beds=1, seen=5, repost_group=g)
    ins(db, 3, a, beds=2, seen=50, repost_group=g)  # different unit, much older start
    db.commit()

    rows = {r["cl_post_id"]: r
            for r in client.get("/api/listings", params={"status": "all"}).json()["data"]}
    # The two 1BRs roll up together...
    assert rows[1]["repost_count"] == 2 and rows[2]["repost_count"] == 2
    # ...the 2BR is its own partition, not blended into the 1BRs' count.
    assert rows[3]["repost_count"] == 1
    # group_first_seen for the 1BR partition ignores the 2BR's older start.
    assert rows[1]["group_first_seen"].startswith(ts(20).date().isoformat())
    assert rows[3]["group_first_seen"].startswith(ts(50).date().isoformat())


def test_listings_reposted_filter(db):
    import uuid
    a = hoods(db)[0]
    g = uuid.uuid4()
    ins(db, 1, a, seen=10, repost_group=g)
    ins(db, 2, a, seen=3, repost_group=g)
    ins(db, 3, a, seen=5)                                 # ungrouped → excluded
    db.commit()
    r = client.get("/api/listings", params={"reposted": "true"}).json()
    assert {d["cl_post_id"] for d in r["data"]} == {1, 2} and r["total"] == 2


# --- listings geo (map markers) -------------------------------------------

def test_listings_geo_active_and_geocoded_only(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=3000, beds=1, lat=37.76, lng=-122.44)
    ins(db, 2, h, price=5000, beds=2, lat=37.77, lng=-122.42)
    ins(db, 3, h, price=3000, beds=1, seen=5, delisted=1, lat=37.75, lng=-122.43)
    ins(db, 4, h, price=3000, beds=1)                     # null geo → skipped
    db.commit()
    r = client.get("/api/listings/geo").json()
    assert {row["cl_post_id"] for row in r} == {1, 2}     # active + geocoded
    row = next(x for x in r if x["cl_post_id"] == 1)
    assert (row["lat"], row["lng"], row["price"], row["beds"]) == (37.76, -122.44, 3000, 1)
    # Bulk feed: no CL title/url republished (litigation-risk pattern — see 2ad0eb3).
    assert "title" not in row and "url" not in row


def test_listings_geo_filters(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=2000, beds=1, lat=37.76, lng=-122.44)
    ins(db, 2, h, price=5000, beds=2, lat=37.77, lng=-122.42)
    db.commit()
    get = lambda p: {r["cl_post_id"] for r in client.get("/api/listings/geo", params=p).json()}
    assert get({"beds": 1}) == {1}
    assert get({"min_price": 3000}) == {2}
    assert get({"max_price": 3000}) == {1}


def test_listings_geo_rounds_coords_for_privacy(db):
    """Served lat/lng are rounded to 3dp (~110m) so exact addresses aren't exposed."""
    h = hoods(db)[0]
    ins(db, 1, h, lat=37.761234567, lng=-122.443216789)
    db.commit()
    row = client.get("/api/listings/geo").json()[0]
    assert (row["lat"], row["lng"]) == (37.761, -122.443)


# --- neighborhoods geojson (choropleth) -----------------------------------

def test_neighborhoods_geojson_feature_collection(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=2000, beds=1, sqft=1000, lat=37.76, lng=-122.44)
    ins(db, 2, h, price=4000, beds=1, sqft=1000, lat=37.77, lng=-122.42)
    db.commit()
    refresh_matviews()
    fc = client.get("/api/meta/neighborhoods.geojson").json()
    assert fc["type"] == "FeatureCollection" and len(fc["features"]) > 0
    for f in fc["features"]:
        assert f["type"] == "Feature"
        assert f["geometry"]["type"] in ("Polygon", "MultiPolygon")
        p = f["properties"]
        assert {"id", "name", "median_rent", "inventory"} <= p.keys()
    seeded = next(f for f in fc["features"] if f["properties"]["id"] == h)
    assert seeded["properties"]["median_rent"] == 3000   # median {2000, 4000}
    assert seeded["properties"]["inventory"] == 2


# --- meta -----------------------------------------------------------------

def test_last_run_returns_latest(db):
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status, pages_fetched, "
        "new_count) VALUES (%s, %s, 'ok', 4, 100)", (ts(1), ts(1)))
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status, pages_fetched, "
        "new_count) VALUES (%s, %s, 'blocked', 6, 42)", (ts(0.1), ts(0.05)))
    db.commit()
    r = client.get("/api/meta/last-run").json()
    assert r["status"] == "blocked" and r["pages_fetched"] == 6 and r["new_count"] == 42
    assert r["finished_at"] is not None


def test_last_run_exposes_configured_scrape_interval(db):
    # Config passthrough, not per-run -- the frontend footer sources its
    # "refreshed every Nh" copy from this instead of a hardcoded literal.
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status) "
        "VALUES (%s, %s, 'ok')", (ts(0.05), ts(0.01)))
    db.commit()
    r = client.get("/api/meta/last-run").json()
    assert r["scrape_interval_hours"] == settings.scrape_interval_hours


def test_last_run_null_when_empty(db):
    db.commit()
    r = client.get("/api/meta/last-run")
    assert r.status_code == 200 and r.json() is None


def test_last_run_stale_when_finished_run_too_old(db):
    # threshold = 2x scrape_interval_hours (default 2h) = 4h; 1 day ago is stale.
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status) "
        "VALUES (%s, %s, 'ok')", (ts(1.1), ts(1)))
    db.commit()
    r = client.get("/api/meta/last-run").json()
    assert r["stale"] is True


def test_last_run_not_stale_when_recent(db):
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status) "
        "VALUES (%s, %s, 'ok')", (ts(0.05), ts(0.01)))
    db.commit()
    r = client.get("/api/meta/last-run").json()
    assert r["stale"] is False


def test_last_run_stale_when_still_running_and_old(db):
    # A run that never finished is judged by started_at; long ago -> stale.
    db.execute(
        "INSERT INTO scrape_runs (started_at, status) VALUES (%s, 'running')",
        (ts(1),))
    db.commit()
    r = client.get("/api/meta/last-run").json()
    assert r["status"] == "running" and r["finished_at"] is None and r["stale"] is True


def test_last_run_snapshot_stale_when_matview_refresh_failed(db):
    # A healthy, recent run whose post-write matview refresh failed: the
    # scraper itself isn't stale, but the served snapshot is.
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status, matviews_refreshed) "
        "VALUES (%s, %s, 'ok', false)", (ts(0.05), ts(0.01)))
    db.commit()
    r = client.get("/api/meta/last-run").json()
    assert r["stale"] is False
    assert r["matviews_refreshed"] is False
    assert r["snapshot_stale"] is True


def test_last_run_snapshot_not_stale_when_matview_refresh_ok(db):
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status, matviews_refreshed) "
        "VALUES (%s, %s, 'ok', true)", (ts(0.05), ts(0.01)))
    db.commit()
    r = client.get("/api/meta/last-run").json()
    assert r["matviews_refreshed"] is True
    assert r["snapshot_stale"] is False


def test_last_run_snapshot_not_stale_when_refresh_not_attempted(db):
    # NULL matviews_refreshed (e.g. a run that errored/blocked before reaching
    # the refresh step) isn't itself a stale-snapshot signal -- run status
    # already surfaces that failure mode.
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status) "
        "VALUES (%s, %s, 'ok')", (ts(0.05), ts(0.01)))
    db.commit()
    r = client.get("/api/meta/last-run").json()
    assert r["matviews_refreshed"] is None
    assert r["snapshot_stale"] is False


def test_meta_neighborhoods_dropdown(db):
    r = client.get("/api/meta/neighborhoods").json()
    assert len(r) > 0
    assert all("id" in n and "name" in n for n in r)


def test_meta_neighborhoods_sorted_localecompare(db):
    # localeCompare-equivalent: a space sorts before letters, so a multi-word
    # prefix precedes its concatenated sibling (the en_US collation inverts this).
    names = [n["name"] for n in client.get("/api/meta/neighborhoods").json()]
    assert names.index("West of Twin Peaks") < names.index("Western Addition")


# --- listings amenity filters + exposure ----------------------------------

def test_listings_amenity_filters(db):
    a = hoods(db)[0]
    for pid in range(1, 6):
        ins(db, pid, a, beds=1, seen=1)
    set_attrs(db, 1, {"pets_cat": "cats ok", "laundry": "in_unit",
                      "parking": "garage", "housing_type": "condo"})
    set_attrs(db, 2, {"pets_dog": "dogs ok", "laundry": "on_site",
                      "parking": "street", "housing_type": "apartment"})
    set_attrs(db, 3, {"pets_cat": "cats ok", "pets_dog": "dogs ok"})
    set_attrs(db, 4, {"parking": "off_street", "housing_type": "house"})
    # pid 5: no attrs
    db.commit()

    get = lambda p: {r["cl_post_id"]
                     for r in client.get("/api/listings", params=p).json()["data"]}
    assert get({"pets": "cat"}) == {1, 3}
    assert get({"pets": "dog"}) == {2, 3}
    assert get({"pets": "any"}) == {1, 2, 3}
    assert get({"laundry_in_unit": "true"}) == {1}
    assert get({"parking": "true"}) == {1, 4}          # garage + off_street; street out
    assert get({"housing_type": "condo"}) == {1}
    assert get({"housing_type": "apartment"}) == {2}
    assert client.get("/api/listings",
                      params={"housing_type": "mansion"}).status_code == 422
    assert client.get("/api/listings",
                      params={"pets": "bird"}).status_code == 422


def test_listings_exposes_amenities_object(db):
    a = hoods(db)[0]
    ins(db, 1, a, beds=1, seen=1)
    ins(db, 2, a, beds=1, seen=1)
    set_attrs(db, 1, {"pets_cat": "x", "is_furnished": "x", "no_smoking": "x",
                      "laundry": "in_unit", "parking": "garage",
                      "housing_type": "loft"})
    db.commit()
    rows = {r["cl_post_id"]: r["amenities"]
            for r in client.get("/api/listings").json()["data"]}
    assert rows[1] == {"pets_cat": True, "pets_dog": False, "furnished": True,
                       "no_smoking": True, "laundry": "in_unit",
                       "parking": "garage", "housing_type": "loft"}
    # No attrs → all flags false, enums null.
    assert rows[2] == {"pets_cat": False, "pets_dog": False, "furnished": False,
                       "no_smoking": False, "laundry": None, "parking": None,
                       "housing_type": None}


# --- market overview ------------------------------------------------------

def test_market_by_beds_percentiles_and_bucket(db):
    a = hoods(db)[0]
    # beds=1: five known prices → exact percentile_cont.
    for i, p in enumerate((2000, 2500, 3000, 3500, 4000)):
        ins(db, 10 + i, a, price=p, beds=1, seen=1)
    # beds 3 and 4 are now DISTINCT buckets (no longer collapsed).
    ins(db, 30, a, price=6000, beds=3, seen=1)
    ins(db, 32, a, price=6500, beds=4, seen=1)
    # beds 5 and 6 collapse into the "5+" bucket.
    ins(db, 31, a, price=8000, beds=5, seen=1)
    ins(db, 33, a, price=10000, beds=6, seen=1)
    ins(db, 40, a, price=9999, beds=1, seen=9, delisted=1)   # delisted → excluded
    db.commit()

    r = client.get("/api/stats/market").json()
    by = {b["label"]: b for b in r["by_beds"]}
    assert by["1"]["count"] == 5
    assert (by["1"]["p10"], by["1"]["median"], by["1"]["p90"]) == (2200, 3000, 3800)
    assert by["3"]["beds"] == 3 and by["3"]["count"] == 1        # distinct, not collapsed
    assert by["4"]["beds"] == 4 and by["4"]["count"] == 1        # distinct, not collapsed
    assert by["5+"]["beds"] == 5 and by["5+"]["count"] == 2      # 5br + 6br collapsed
    assert by["5+"]["median"] == 9000


def test_market_supply_last_14_days(db):
    a = hoods(db)[0]
    ins(db, 1, a, seen=2)                       # new 2d ago
    ins(db, 2, a, seen=2)                       # new 2d ago
    ins(db, 3, a, seen=30, delisted=3)          # delisted 3d ago
    ins(db, 4, a, seen=40, delisted=20)         # delisted 20d ago → outside window
    db.commit()
    r = client.get("/api/stats/market").json()
    supply = {p["day"]: p for p in r["supply"]}
    assert len(r["supply"]) == 14
    assert supply[pacific_date(2)]["new_count"] == 2
    assert supply[pacific_date(3)]["delisted_count"] == 1
    assert pacific_date(20) not in supply


def test_market_cuts_share_and_median(db):
    a = hoods(db)[0]
    for pid in range(1, 5):
        ins(db, pid, a, beds=1, seen=12)
    ph(db, 1, (3000, 8), (2700, 3))             # cut -10%
    ph(db, 2, (4000, 8), (3600, 3))             # cut -10%
    ph(db, 3, (3000, 5), (3300, 2))             # raise → not a cut
    # pid 4: no history
    db.commit()
    r = client.get("/api/stats/market").json()["cuts"]
    assert r["share_with_cut"] == 0.5           # 2 of 4 active
    assert r["median_cut_pct"] == -0.1          # median(-0.10, -0.10)


def test_market_amenities_share_and_price_gap(db):
    a = hoods(db)[0]
    # beds=1 bucket: 4 with pets (cheaper), 4 without (pricier) → beds-matched.
    for i, p in enumerate((2000, 2200, 2400, 2600)):
        ins(db, 10 + i, a, price=p, beds=1, seen=1)
        set_attrs(db, 10 + i, {"pets_cat": "x"})
    for i, p in enumerate((3000, 3200, 3400, 3600)):
        ins(db, 20 + i, a, price=p, beds=1, seen=1)
    db.commit()
    r = client.get("/api/stats/market").json()
    am = {x["key"]: x for x in r["amenities"]}
    assert set(am) == {"pets_any", "cat", "dog", "laundry_in_unit",
                       "parking", "furnished", "no_smoking"}
    cat = am["cat"]
    assert cat["share"] == 0.5                   # 4 of 8 active
    assert cat["median_price"] == 2300           # median(2000..2600)
    assert cat["median_price_without"] == 3300   # median(3000..3600)
    assert am["dog"]["share"] == 0.0


def test_market_reposted_share_and_coverage(db):
    import uuid
    a = hoods(db)[0]
    g = uuid.uuid4()
    ins(db, 1, a, beds=1, seen=10, repost_group=g)
    ins(db, 2, a, beds=1, seen=3, repost_group=g)
    ins(db, 3, a, beds=1, seen=5)                # ungrouped
    ins(db, 4, a, beds=1, seen=5)
    set_attrs(db, 1, {"laundry": "in_unit", "parking": "garage",
                      "housing_type": "condo"})
    db.commit()
    r = client.get("/api/stats/market").json()
    assert r["reposted_share"] == 0.5            # 2 of 4 active in a group >= 2
    cov = r["coverage"]
    assert cov["active_total"] == 4
    assert cov["laundry"] == 0.25 and cov["parking"] == 0.25
    assert cov["housing_type"] == 0.25


def test_market_empty_db_is_safe(db):
    db.commit()
    r = client.get("/api/stats/market")
    assert r.status_code == 200
    body = r.json()
    assert body["by_beds"] == [] and body["reposted_share"] == 0.0
    assert body["cuts"]["share_with_cut"] == 0.0
    assert len(body["supply"]) == 14


# --- listing detail -------------------------------------------------------

def test_detail_active_full_blocks(db):
    # Active listing with a comp bucket (>= COMP_MIN_SAMPLE), a price history, and
    # a repost group → every block populated, post_mortem null.
    import uuid
    a = hoods(db)[0]
    g = uuid.uuid4()
    # subject: beds=1, price 2700; bucket also has 4 comps → n=5, median 3000.
    ins(db, 1, a, price=2700, beds=1, seen=12, repost_group=g)
    for i, p in enumerate((3000, 3000, 3000, 4000)):
        ins(db, 10 + i, a, price=p, beds=1, seen=1)
    ins(db, 2, a, price=2600, beds=1, seen=3, delisted=1, repost_group=g)  # delisted member
    ph(db, 1, (3000, 10), (2700, 3))                 # -10% total cut
    db.commit()

    r = client.get("/api/listings/1").json()
    assert r["listing"]["cl_post_id"] == 1 and r["listing"]["price"] == 2700
    # active row: archive extras null.
    assert r["listing"]["delisted_at"] is None
    assert r["listing"]["final_price"] is None and r["listing"]["total_cut_pct"] is None
    # timeline ascending.
    assert [p["price"] for p in r["price_timeline"]] == [3000, 2700]
    c = r["comps"]
    assert c["n"] == 5 and c["median"] == 3000 and c["p25"] == 3000 and c["p75"] == 3000
    assert c["percentile"] == round(1 / 5, 4)        # only the 2700 subject <= 2700
    assert c["degenerate"] is False                  # 2700..4000 spread
    assert r["listing"]["comps_degenerate"] is False
    rg = r["repost_group"]
    assert rg["total_listings"] == 2
    assert [m["cl_post_id"] for m in rg["members"]] == [1, 2]  # by first_seen
    assert next(m for m in rg["members"] if m["is_self"])["cl_post_id"] == 1
    assert next(m for m in rg["members"] if m["cl_post_id"] == 2)["delisted_at"] is not None
    lc = r["lifecycle"]
    assert lc["status"] == "active" and lc["delisted_at"] is None
    assert lc["days_on_market"] == r["listing"]["days_on_market"]
    assert r["post_mortem"] is None


def test_detail_repost_group_excludes_live_llm_reject(db):
    """D1 defense-in-depth (queries.NOT_HIDDEN_SQL): a listing can be LLM-rejected
    (rejected_listings stage='llm') before the async soft-hide sweep stamps its
    hidden_at, so a bare `hidden_at IS NULL` repost-group scan would still surface
    it -- republishing its verbatim scraped title on a sibling's public detail
    page. _repost_group must apply the same NOT EXISTS guard as listing_detail's
    own row query."""
    import uuid
    a = hoods(db)[0]
    g = uuid.uuid4()
    ins(db, 1, a, beds=1, seen=10, repost_group=g)               # visible
    ins(db, 2, a, beds=1, seen=5, repost_group=g)                # llm-rejected, hidden_at still NULL
    db.execute("INSERT INTO rejected_listings (cl_post_id, stage, reason_code) "
               "VALUES (2, 'llm', 'x')")
    db.commit()

    rg = client.get("/api/listings/1").json()["repost_group"]
    assert rg["total_listings"] == 1
    assert [m["cl_post_id"] for m in rg["members"]] == [1]
    assert "Listing 2" not in [m["title"] for m in rg["members"]]  # no title leak


def test_listing_comps_excludes_live_llm_reject(db):
    """Same D1 gap as above, in _listing_comps' aggregate (comps.deduped_comps_sql
    scans a bare, non-aliased `listings` so needs the NOT EXISTS clause spelled
    against `listings.cl_post_id` rather than NOT_HIDDEN_SQL's l.-aliased form)."""
    a = hoods(db)[0]
    ins(db, 1, a, price=2700, beds=1, seen=12)                   # subject
    for i, p in enumerate((3000, 3000, 3000, 4000)):
        ins(db, 10 + i, a, price=p, beds=1, seen=1)
    ins(db, 20, a, price=100, beds=1, seen=1)                    # llm-rejected outlier
    db.execute("INSERT INTO rejected_listings (cl_post_id, stage, reason_code) "
               "VALUES (20, 'llm', 'x')")
    db.commit()

    c = client.get("/api/listings/1").json()["comps"]
    assert c["n"] == 5 and c["median"] == 3000                   # pid 20 excluded


def test_detail_repost_members_deterministic_order(db):
    # Members sharing first_seen (a bulk scrape) must order by cl_post_id so the
    # list is stable across reloads.
    import uuid
    a = hoods(db)[0]
    g = uuid.uuid4()
    for pid in (3, 1, 4, 2):
        ins(db, pid, a, beds=1, seen=5, repost_group=g)
    db.execute("UPDATE listings SET first_seen = now() - interval '5 days' "
               "WHERE repost_group_id = %s", (g,))
    db.commit()
    members = client.get("/api/listings/1").json()["repost_group"]["members"]
    assert [m["cl_post_id"] for m in members] == [1, 2, 3, 4]


def test_detail_minimal_active_no_comps_no_history(db):
    # Lone listing: thin bucket → comps stats null but n present; no history/group.
    a = hoods(db)[0]
    ins(db, 1, a, price=3000, beds=2, seen=1)
    db.commit()
    r = client.get("/api/listings/1").json()
    assert r["price_timeline"] == []
    assert r["repost_group"] is None and r["post_mortem"] is None
    c = r["comps"]
    assert c["n"] == 1 and c["median"] is None and c["percentile"] is None
    assert c["degenerate"] is True                   # thin (n < COMP_MIN_SAMPLE)
    assert c["is_citywide"] is False                 # citywide tier is thin too
    assert r["listing"]["comps_degenerate"] is True


def test_detail_comps_citywide_fallback(db):
    # Same shape as test_listings_vs_market_citywide_fallback: hood a's beds=3
    # bucket is thin (n=3 < COMP_MIN_SAMPLE=4), but citywide beds=3 spans 9
    # comps across 3 hoods (>= COMP_CITYWIDE_MIN_SAMPLE=8) — _listing_comps
    # should fall back to that tier instead of returning "not enough comps".
    a, b, c_hood = hoods(db)[:3]
    prices = {1: 2000, 2: 2100, 3: 2200,      # hood a (subject's own bucket)
              10: 2300, 11: 2400, 12: 2500,   # hood b
              20: 2600, 21: 2700, 22: 2800}   # hood c
    for pid, hood in ((1, a), (2, a), (3, a), (10, b), (11, b), (12, b),
                      (20, c_hood), (21, c_hood), (22, c_hood)):
        ins(db, pid, hood, price=prices[pid], beds=3, seen=1)
    db.commit()
    r = client.get("/api/listings/1").json()
    c = r["comps"]
    assert c["n"] == 9 and c["median"] == 2400        # citywide median, not hood's
    assert c["p25"] is None and c["p75"] is None and c["percentile"] is None
    assert c["degenerate"] is False                   # 2000..2800 spread
    assert c["is_citywide"] is True
    assert r["listing"]["vs_market_citywide"] is True  # bulk-row field agrees


def test_detail_comps_degenerate_zero_spread(db):
    # 4 comps + subject, all priced 3000: n=5 clears COMP_MIN_SAMPLE so median/
    # percentile compute, but zero spread makes the rank meaningless — flagged.
    a = hoods(db)[0]
    ins(db, 1, a, price=3000, beds=1, seen=1)
    for i in range(4):
        ins(db, 10 + i, a, price=3000, beds=1, seen=1)
    db.commit()
    r = client.get("/api/listings/1").json()
    c = r["comps"]
    assert c["n"] == 5 and c["median"] == 3000 and c["percentile"] is not None
    assert c["degenerate"] is True
    assert r["listing"]["comps_degenerate"] is True


def test_detail_delisted_post_mortem(db):
    a = hoods(db)[0]
    ins(db, 1, a, price=2700, beds=1, seen=20, delisted=2)
    ph(db, 1, (3000, 18), (2850, 9), (2700, 3))      # 3000 → 2700 = -10%
    db.commit()
    r = client.get("/api/listings/1").json()
    assert r["lifecycle"]["status"] == "delisted"
    assert r["listing"]["final_price"] == 2700       # archive extras surfaced
    assert r["listing"]["total_cut_pct"] == -0.1
    pm = r["post_mortem"]
    assert pm["final_price"] == 2700 and pm["initial_price"] == 3000
    assert pm["total_cut_pct"] == -0.1 and pm["days_tracked"] == 18  # 20d - 2d


def test_detail_delisted_no_cut_total_null(db):
    # Single price_history row → no cut computable; post_mortem cut null.
    a = hoods(db)[0]
    ins(db, 1, a, price=3000, beds=1, seen=10, delisted=1)
    ph(db, 1, (3000, 9))
    db.commit()
    r = client.get("/api/listings/1").json()
    assert r["post_mortem"]["total_cut_pct"] is None
    assert r["post_mortem"]["initial_price"] == 3000
    assert r["listing"]["total_cut_pct"] is None     # <2 observations


def test_detail_404_unknown_and_rejected(db):
    a = hoods(db)[0]
    ins(db, 1, a, price=3000, beds=1, seen=1)
    db.execute(
        "INSERT INTO rejected_listings (cl_post_id, stage, reason_code) "
        "VALUES (777, 'rule', 'x')")
    db.commit()
    assert client.get("/api/listings/999999").status_code == 404   # unknown
    assert client.get("/api/listings/777").status_code == 404      # rejected
    assert client.get("/api/listings/1").status_code == 200        # exists
    # int path param can't be shadowed by /listings/geo.
    assert client.get("/api/listings/geo").status_code == 200


# --- delisted browsing (status param) -------------------------------------

def test_listings_status_delisted_sort_and_extras(db):
    a = hoods(db)[0]
    ins(db, 1, a, price=3000, beds=1, seen=20, delisted=5)
    ins(db, 2, a, price=2500, beds=1, seen=30, delisted=2)   # gone more recently
    ins(db, 3, a, price=4000, beds=1, seen=10)               # active → excluded
    ph(db, 1, (3300, 18), (3000, 6))                         # -9.09% total
    db.commit()

    r = client.get("/api/listings", params={"status": "delisted"}).json()
    assert r["total"] == 2
    assert [d["cl_post_id"] for d in r["data"]] == [2, 1]    # delisted_at desc
    d1 = next(d for d in r["data"] if d["cl_post_id"] == 1)
    assert d1["delisted_at"] is not None and d1["final_price"] == 3000
    assert d1["total_cut_pct"] == round(-300 / 3300, 4)
    d2 = next(d for d in r["data"] if d["cl_post_id"] == 2)
    assert d2["total_cut_pct"] is None                       # no history


def test_listings_default_and_status_visibility(db):
    a = hoods(db)[0]
    ins(db, 1, a, price=3000, beds=1, seen=2)               # active
    ins(db, 2, a, price=2500, beds=1, seen=20, delisted=1)  # delisted
    db.commit()
    # Regression lock: default (no status) is default-deny — the delisted row
    # MUST NOT leak into the main Listings view.
    default = client.get("/api/listings").json()
    assert {d["cl_post_id"] for d in default["data"]} == {1}
    # status=active is the same explicit contract as the default.
    active = client.get("/api/listings", params={"status": "active"}).json()
    assert {d["cl_post_id"] for d in active["data"]} == {1}
    # status=delisted → archive only.
    delisted = client.get("/api/listings", params={"status": "delisted"}).json()
    assert {d["cl_post_id"] for d in delisted["data"]} == {2}
    # status=all → the escape hatch: both.
    both = client.get("/api/listings", params={"status": "all"}).json()
    assert {d["cl_post_id"] for d in both["data"]} == {1, 2}


def test_listings_status_delisted_filters_apply(db):
    a, b = hoods(db)[:2]
    ins(db, 1, a, price=3000, beds=1, seen=20, delisted=2)
    ins(db, 2, a, price=6000, beds=2, seen=20, delisted=3)   # beds/price filtered out
    ins(db, 3, b, price=3000, beds=1, seen=20, delisted=4)   # hood filtered out
    db.commit()
    r = client.get("/api/listings",
                   params={"status": "delisted", "hood": a, "beds": 1,
                           "max_price": 4000}).json()
    assert {d["cl_post_id"] for d in r["data"]} == {1}
    # active-only window ignored for the archive (would else empty it).
    r2 = client.get("/api/listings",
                    params={"status": "delisted", "min_dom": 5}).json()
    assert r2["total"] == 3


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


# --- numeric query-param bounds --------------------------------------------
# int4 range is +/-2,147,483,647; unbounded params let a wild value reach a
# `%(x)s::int` cast in SQL and raise psycopg.errors.NumericValueOutOfRange (an
# unhandled 500). Bounds reject that as an ordinary 422 well before the DB.

def test_listings_numeric_bounds_rejected(db):
    bad = {"hood": 99_999_999_999}, {"beds": 101}, {"beds": -1}, \
        {"min_price": -1}, {"max_price": 100_000_001}, \
        {"min_sqft": -1}, {"min_sqft": 1_000_001}, {"page": 1_001}
    for params in bad:
        assert client.get("/api/listings", params=params).status_code == 422, params


def test_listings_geo_numeric_bounds_rejected(db):
    bad = {"beds": -1}, {"min_price": -1}, {"max_price": 100_000_001}
    for params in bad:
        assert client.get("/api/listings/geo", params=params).status_code == 422, params


def test_stats_numeric_bounds_rejected(db):
    assert client.get("/api/stats/trends",
                      params={"hood": 99_999_999_999}).status_code == 422
    assert client.get("/api/stats/velocity",
                      params={"beds": 101}).status_code == 422
    assert client.get("/api/stats/budget",
                      params={"max_price": 100_000_001}).status_code == 422


# --- global exception handlers ---------------------------------------------

def _fake_request(path: str = "/api/listings") -> Request:
    return Request({"type": "http", "path": path, "headers": []})


def test_data_error_handler_maps_to_400():
    resp = data_error_handler(
        _fake_request(), psycopg.errors.NumericValueOutOfRange("value out of range"))
    assert resp.status_code == 400
    assert json.loads(resp.body) == {"detail": "invalid query parameter"}


def test_unhandled_error_handler_maps_to_500():
    resp = unhandled_error_handler(_fake_request(), RuntimeError("boom"))
    assert resp.status_code == 500
    assert json.loads(resp.body) == {"detail": "internal server error"}
