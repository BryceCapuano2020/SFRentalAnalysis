"""API tests for /stats/negotiation. Reuses the seeding helpers from test_api
(shared compose `db`, auto-skips if down)."""
from __future__ import annotations

import pytest

from tests.test_api import client, hoods, ins, ph, refresh_matviews

pytestmark = pytest.mark.db


def seed_delist_norm(db, hood, *, beds=1, n=5, start=40, delisted=30, first=200):
    """n delisted listings in hood x beds with days-to-delist = start - delisted."""
    for i in range(n):
        ins(db, first + i, hood, beds=beds, seen=start, delisted=delisted)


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


def test_negotiation_hood_filter(db):
    a, b = hoods(db)[:2]
    seed_delist_norm(db, a, beds=1, n=5)
    seed_delist_norm(db, b, beds=1, n=5, first=300)
    db.commit()
    refresh_matviews()

    r = client.get("/api/stats/negotiation", params={"hood": a}).json()
    hoods_out = {h["neighborhood_id"] for h in r["time_to_delist"]["by_hood"]}
    assert hoods_out == {a}                # other hood excluded by the filter


def test_negotiation_dtd_collapses_5_plus_bucket(db):
    a = hoods(db)[0]
    seed_delist_norm(db, a, beds=5, n=3, start=40, delisted=30)   # dtd = 10d each
    seed_delist_norm(db, a, beds=6, n=2, start=50, delisted=30, first=250)  # dtd = 20d each
    db.commit()
    refresh_matviews()

    r = client.get("/api/stats/negotiation").json()
    by_beds = {b["beds"]: b for b in r["time_to_delist"]["by_beds"]}
    assert by_beds[5]["n"] == 5                            # 3 (beds=5) + 2 (beds=6)
    assert abs(by_beds[5]["median_days"] - 10) < 0.5        # median{10,10,10,20,20}


def test_negotiation_dtd_not_blended_across_mixed_beds_group(db):
    """Finding D2: a drifted repost_group_id spanning two different physical
    units (a 1BR and a 2BR sharing one group id, matcher-era NULL-beds bridge)
    must not let one unit's market start pull the other's time-to-delist —
    each beds bucket computes its own group_start (queries._NEG_DTD_CTE)."""
    import uuid
    a = hoods(db)[0]
    g = uuid.uuid4()
    # 2BR: posted 60d ago, delisted 30d ago -> dtd = 30d if scoped correctly.
    ins(db, 1, a, beds=2, seen=60, posted=60, delisted=30, repost_group=g)
    # 1BR sharing the SAME repost_group_id: posted 15d ago, delisted 5d ago
    # -> dtd = 10d if scoped correctly; blended, either side would drift.
    ins(db, 2, a, beds=1, seen=15, posted=15, delisted=5, repost_group=g)
    db.commit()
    refresh_matviews()

    r = client.get("/api/stats/negotiation").json()
    by_beds = {b["beds"]: b for b in r["time_to_delist"]["by_beds"]}
    assert abs(by_beds[2]["median_days"] - 30) < 0.5
    assert abs(by_beds[1]["median_days"] - 10) < 0.5


def test_negotiation_dtd_excludes_outage_inflated_delist(db):
    """A delist whose last-observed-present timestamp trails delisted_at by a
    scraper-outage-sized gap must not pollute the time-to-delist median
    (queries.NOT_OUTAGE_INFLATED_SQL) -- only its timing is untrustworthy."""
    a = hoods(db)[0]
    seed_delist_norm(db, a, beds=1, n=5)          # dtd = 10d each, normal gap
    # Same dtd (10d) on paper, but last observed 5d BEFORE delisted_at (35d
    # ago vs. 30d ago) -- an outage gap far past the 24h exclusion threshold.
    ins(db, 500, a, beds=1, seen=40, delisted=30, last_seen=35)
    db.commit()
    refresh_matviews()

    r = client.get("/api/stats/negotiation").json()
    by_beds = {b["beds"]: b for b in r["time_to_delist"]["by_beds"]}
    assert by_beds[1]["n"] == 5                   # outage row excluded, not 6
    assert abs(by_beds[1]["median_days"] - 10) < 0.5
