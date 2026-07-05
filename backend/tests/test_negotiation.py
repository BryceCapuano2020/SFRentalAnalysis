"""API tests for the A2 leverage surface: the detail leverage block, list
leverage_tier + filter, /stats/negotiation, and /meta/methodology. Reuses the
seeding helpers from test_api (shared compose `db`, auto-skips if down)."""
from __future__ import annotations

import uuid

import pytest

from sfrentals import leverage as L
from tests.test_api import client, hoods, ins, ph, refresh_matviews

pytestmark = pytest.mark.db


def seed_delist_norm(db, hood, *, beds=1, n=5, start=40, delisted=30, first=200):
    """n delisted listings in hood x beds with days-to-delist = start - delisted,
    so mv_delist_norms gets a median-days row of sample n."""
    for i in range(n):
        ins(db, first + i, hood, beds=beds, seen=start, delisted=delisted)


# --- detail leverage block -------------------------------------------------

def test_detail_leverage_block_strong(db):
    a = hoods(db)[0]
    seed_delist_norm(db, a, beds=1, n=5)          # norm median = 10d, n=5
    ins(db, 1, a, beds=1, price=3000, seen=30)    # dom ~30 -> ratio 3 (> 1.5)
    ph(db, 1, (3200, 30), (3000, 10), (2900, 2))  # 2 cuts, net -9.4% (>= 5%)
    db.commit()
    refresh_matviews()

    lev = client.get("/api/listings/1").json()["leverage"]
    assert lev["tier"] == "strong" and lev["reason"] is None
    mt = lev["components"]["market_time"]
    assert mt["norm_n"] == 5 and mt["ratio"] > 1.5 and mt["scope"] in (
        "neighborhood", "citywide")
    cu = lev["components"]["cuts"]
    assert cu["count"] == 2 and cu["cumulative_pct"] <= -0.05
    # thin active comp bucket (only this listing) -> price_position null.
    assert lev["components"]["price_position"]["percentile"] is None


def test_detail_delisted_price_position_matches_comps(db):
    """A delisted listing's leverage price_position uses the SAME active-bucket
    percentile the comps block computes — one source of truth, not null."""
    a = hoods(db)[0]
    # 10 active comps in a x 1BR: two priced <= 2000, eight above.
    ins(db, 10, a, beds=1, price=1900, seen=2)
    ins(db, 11, a, beds=1, price=2000, seen=2)
    for i in range(8):
        ins(db, 12 + i, a, beds=1, price=3000, seen=2)
    # Subject delisted at 2000 → 2 of 10 actives at/below → percentile 0.2, n=10.
    ins(db, 1, a, beds=1, price=2000, seen=20, delisted=2)
    db.commit()
    refresh_matviews()

    r = client.get("/api/listings/1").json()
    pp = r["leverage"]["components"]["price_position"]
    assert pp == {"percentile": 0.2, "n": 10}
    assert r["comps"]["percentile"] == 0.2       # same value, one source of truth


def test_detail_price_position_dedups_repost_group(db):
    """A repost farm's dupes must not manufacture extra comps for the
    detail-view comps block or leverage.price_position, matching the
    gate's deduped comp methodology (comps.deduped_comps_sql). A 3-post farm
    all priced 1500 collapses to ONE comp at 1500; 3 standalone comps at
    3000/4000/5000 round out the bucket to n=4 (== COMP_MIN_SAMPLE) distinct
    units, not the 6 raw rows. Subject (delisted, not in the farm) priced at
    3200: deduped comps <= 3200 are {1500, 3000} -> percentile 0.5, n=4 — NOT
    the pre-dedup 4/6 = 0.667 a raw-row count would give."""
    a = hoods(db)[0]
    farm = uuid.uuid4()
    for pid in (20, 21, 22):
        ins(db, pid, a, beds=1, price=1500, seen=5, repost_group=farm)
    ins(db, 30, a, beds=1, price=3000, seen=5)
    ins(db, 31, a, beds=1, price=4000, seen=5)
    ins(db, 32, a, beds=1, price=5000, seen=5)
    ins(db, 1, a, beds=1, price=3200, seen=20, delisted=2)
    db.commit()
    refresh_matviews()

    r = client.get("/api/listings/1").json()
    assert r["comps"] == {"n": 4, "median": 3500, "p25": 2625, "p75": 4250,
                          "percentile": 0.5, "degenerate": False}
    pp = r["leverage"]["components"]["price_position"]
    assert pp == {"percentile": 0.5, "n": 4}


def test_list_sort_lev_orders_by_tier(db):
    """sort=lev ranks strong > moderate > limited > NULL (insufficient last)."""
    a = hoods(db)[0]
    seed_delist_norm(db, a, beds=1, n=5)
    ins(db, 1, a, beds=1, price=3000, seen=30)       # strong
    ph(db, 1, (3200, 30), (3000, 10), (2900, 2))
    ins(db, 2, a, beds=1, price=3000, seen=8)        # moderate (single cut)
    ph(db, 2, (3000, 8), (2950, 2))
    ins(db, 3, a, beds=1, price=3000, seen=8)        # limited
    ins(db, 4, a, beds=2, price=3000, seen=8)        # no anchors → tier NULL
    db.commit()
    refresh_matviews()

    order = [r["cl_post_id"] for r in client.get(
        "/api/listings", params={"sort": "lev", "status": "active"}).json()["data"]]
    assert order == [1, 2, 3, 4]


def test_detail_leverage_insufficient_data(db):
    a = hoods(db)[0]
    ins(db, 1, a, beds=1, price=3000, seen=5)     # no comps, no norms
    db.commit()
    refresh_matviews()

    lev = client.get("/api/listings/1").json()["leverage"]
    assert lev["tier"] is None and lev["reason"] == "insufficient_data"


# --- list leverage_tier + filter -------------------------------------------

def test_list_leverage_tier_and_filter(db):
    a = hoods(db)[0]
    seed_delist_norm(db, a, beds=1, n=5)
    # strong: stale + 2 cuts + depth.
    ins(db, 1, a, beds=1, price=3000, seen=30)
    ph(db, 1, (3200, 30), (3000, 10), (2900, 2))
    # moderate: a single cut only (1 point).
    ins(db, 2, a, beds=1, price=3000, seen=8)
    ph(db, 2, (3000, 8), (2950, 2))
    # limited: on-pace, no cuts.
    ins(db, 3, a, beds=1, price=3000, seen=8)
    db.commit()
    refresh_matviews()

    rows = {r["cl_post_id"]: r for r in client.get("/api/listings").json()["data"]}
    assert rows[1]["leverage_tier"] == "strong"
    assert rows[2]["leverage_tier"] == "moderate"
    assert rows[3]["leverage_tier"] == "limited"

    strong = client.get("/api/listings", params={"leverage": "strong"}).json()
    assert {r["cl_post_id"] for r in strong["data"]} == {1}
    assert strong["total"] == 1

    moderate = client.get("/api/listings", params={"leverage": "moderate"}).json()
    assert {r["cl_post_id"] for r in moderate["data"]} == {1, 2}   # strong + moderate


def test_list_filter_matches_python_tier(db):
    """The SQL filter must agree with the Python-computed leverage_tier."""
    a = hoods(db)[0]
    seed_delist_norm(db, a, beds=1, n=5)
    ins(db, 1, a, beds=1, price=3000, seen=30)
    ph(db, 1, (3200, 30), (3000, 10), (2900, 2))
    ins(db, 2, a, beds=1, price=3000, seen=8)
    ph(db, 2, (3000, 8), (2950, 2))
    ins(db, 3, a, beds=1, price=3000, seen=8)
    db.commit()
    refresh_matviews()

    everyone = client.get("/api/listings").json()["data"]
    py_strong = {r["cl_post_id"] for r in everyone if r["leverage_tier"] == "strong"}
    sql_strong = {r["cl_post_id"] for r in
                  client.get("/api/listings", params={"leverage": "strong"}).json()["data"]}
    assert py_strong == sql_strong


# --- /stats/negotiation ----------------------------------------------------

def test_negotiation_stats(db):
    a = hoods(db)[0]
    seed_delist_norm(db, a, beds=1, n=5)          # dtd = 10d each
    ins(db, 100, a, beds=1, price=3000, seen=20)
    ph(db, 100, (3200, 20), (3000, 10), (2900, 2))  # first cut day 10, net -9.4%
    db.commit()
    refresh_matviews()

    r = client.get("/api/stats/negotiation").json()

    by_beds = {b["beds"]: b for b in r["time_to_delist"]["by_beds"]}
    assert by_beds[1]["n"] == 5 and abs(by_beds[1]["median_days"] - 10) < 0.5
    assert any(h["neighborhood_id"] == a for h in r["time_to_delist"]["by_hood"])

    assert r["days_to_first_cut"]["n"] == 1
    assert abs(r["days_to_first_cut"]["median_days"] - 10) < 0.5

    # net cut ~9.4% lands in the 5-10% bucket.
    b = next(x for x in r["cut_depth"] if x["min"] == 0.05 and x["max"] == 0.10)
    assert b["count"] == 1

    top = r["biggest_active_cuts"]
    assert top[0]["cl_post_id"] == 100 and top[0]["initial_price"] == 3200
    assert top[0]["cut_pct"] < -0.09

    mix = r["leverage_mix"]
    assert mix["strong"] == 1              # only active is the stale, cut listing
    assert sum(mix.values()) == 1


def test_negotiation_hood_filter(db):
    a, b = hoods(db)[:2]
    seed_delist_norm(db, a, beds=1, n=5)
    seed_delist_norm(db, b, beds=1, n=5, first=300)
    db.commit()
    refresh_matviews()

    r = client.get("/api/stats/negotiation", params={"hood": a}).json()
    hoods_out = {h["neighborhood_id"] for h in r["time_to_delist"]["by_hood"]}
    assert hoods_out == {a}                # other hood excluded by the filter


# --- /meta/methodology -----------------------------------------------------

def test_methodology_endpoint(db):
    m = client.get("/api/meta/methodology").json()
    assert {c["name"] for c in m["components"]} == {
        "price_position", "market_time", "cuts", "repost_persistence", "competition"}
    assert m["tiers"]["strong_min_points"] == L.STRONG_MIN_POINTS
    assert m["components"][1]["thresholds"]["stale_ratio"] == L.STALE_RATIO
    assert "insufficient_data" in m["tiers"]


def test_low_norm_sql_matches_python(db):
    """SQL tier must agree with Python when norm median is below the credibility
    floor (MIN_CREDIBLE_NORM_DAYS) — exercises the new lev_min_credible_norm param."""
    a = hoods(db)[0]
    # seed a norm with 1-day median (< 2.0 floor) but ample sample (n=5).
    seed_delist_norm(db, a, beds=1, n=5, start=41, delisted=40)   # dtd = 1d
    # active comp bucket (>= COMP_MIN_SAMPLE) keeps price_position as the anchor so
    # the row stays gradable once the sub-2-day norm is discarded; subject priced low.
    for i in range(4):
        ins(db, 20 + i, a, beds=1, price=3200, seen=5)
    ins(db, 1, a, beds=1, price=3000, seen=5)
    ph(db, 1, (3000, 5), (2900, 2))    # one cut — gives 1 point (moderate) IF norm absent
    db.commit()
    refresh_matviews()

    everyone = client.get("/api/listings").json()["data"]
    py_tier = next(r["leverage_tier"] for r in everyone if r["cl_post_id"] == 1)
    sql_strong = {r["cl_post_id"] for r in
                  client.get("/api/listings", params={"leverage": "strong"}).json()["data"]}
    sql_moderate = {r["cl_post_id"] for r in
                    client.get("/api/listings", params={"leverage": "moderate"}).json()["data"]}

    # Python and SQL agree: norm is discarded, listing gets moderate (1 cut = 1 point).
    assert py_tier == "moderate"
    assert 1 not in sql_strong
    assert 1 in sql_moderate
