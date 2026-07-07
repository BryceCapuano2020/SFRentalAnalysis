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


def test_negotiation_combined_beds_hood_cuts_pins_merged_query(db):
    """E4: by_beds/by_hood now share one GROUPING SETS round trip, and
    days_to_first_cut/cut_depth share one price_history scan. Pins every
    number across two beds x two neighborhoods x a repost group, so a demux
    mistake in either merge (wrong grouping column, wrong FILTER) shows up as
    a wrong value here rather than just "the query still returns something"."""
    a, b = hoods(db)[:2]

    # hoodA/beds=1: a 2-member repost group -- group start is the EARLIEST
    # member's first_seen (50d ago), so the later repost's dtd is measured
    # from that shared start (35d), not its own post-to-delist span (5d).
    import uuid
    g = uuid.uuid4()
    ins(db, 1, a, beds=1, seen=50, delisted=40, repost_group=g)   # dtd = 10d
    ins(db, 2, a, beds=1, seen=20, delisted=15, repost_group=g)   # dtd = 35d (group-scoped)

    # hoodB/beds=2: two independent delisted listings, dtd = 30d each.
    seed_delist_norm(db, b, beds=2, n=2, start=50, delisted=20, first=400)

    # Active listings with price cuts, one per hood/beds, distinct depths/days.
    ins(db, 100, a, beds=1, price=2800, seen=30)
    ph(db, 100, (3000, 30), (2850, 15), (2800, 5))   # first cut day 15, mag ~6.67%
    ins(db, 200, b, beds=2, price=3520, seen=20)
    ph(db, 200, (4000, 20), (3520, 8))                # first cut day 12, mag 12%
    db.commit()
    refresh_matviews()

    r = client.get("/api/stats/negotiation").json()

    by_beds = {x["beds"]: x for x in r["time_to_delist"]["by_beds"]}
    assert by_beds[1]["n"] == 2 and abs(by_beds[1]["median_days"] - 22.5) < 0.5
    assert by_beds[2]["n"] == 2 and abs(by_beds[2]["median_days"] - 30) < 0.5

    by_hood = {x["neighborhood_id"]: x for x in r["time_to_delist"]["by_hood"]}
    assert by_hood[a]["n"] == 2 and abs(by_hood[a]["median_days"] - 22.5) < 0.5
    assert by_hood[b]["n"] == 2 and abs(by_hood[b]["median_days"] - 30) < 0.5

    assert r["days_to_first_cut"]["n"] == 2
    assert abs(r["days_to_first_cut"]["median_days"] - 13.5) < 0.5

    depth = {(x["min"], x["max"]): x["count"] for x in r["cut_depth"]}
    assert depth[(0.05, 0.10)] == 1     # listing 100, ~6.67%
    assert depth[(0.10, 0.15)] == 1     # listing 200, 12%
    assert depth[(0.0, 0.02)] == 0

    top = r["biggest_active_cuts"]
    assert [t["cl_post_id"] for t in top] == [200, 100]   # deepest cut first
    assert top[0]["initial_price"] == 4000 and top[0]["cut_pct"] < -0.11
    assert top[1]["initial_price"] == 3000 and -0.07 < top[1]["cut_pct"] < -0.06


def test_negotiation_excludes_hidden_listing_cuts(db):
    """A soft-hidden (scam-suspect) listing's price cut must not leak into
    days_to_first_cut / cut_depth / biggest_active_cuts (mirrors market()'s
    hidden_at exclusion)."""
    a = hoods(db)[0]
    ins(db, 100, a, beds=1, price=2800, seen=30)
    ph(db, 100, (3000, 30), (2800, 15))            # visible: first cut day 15, mag ~6.67%

    ins(db, 200, a, beds=1, price=1500, seen=30)
    ph(db, 200, (3000, 30), (1500, 5))              # hidden: 50% cut, must be excluded
    db.execute(
        "UPDATE listings SET hidden_at = now() - interval '1 day', "
        "hidden_reason = 'below_market_scam' WHERE cl_post_id = 200")
    db.commit()
    refresh_matviews()

    r = client.get("/api/stats/negotiation").json()
    assert r["days_to_first_cut"]["n"] == 1
    assert abs(r["days_to_first_cut"]["median_days"] - 15) < 0.5

    depth = {(x["min"], x["max"]): x["count"] for x in r["cut_depth"]}
    assert depth[(0.05, 0.10)] == 1        # only listing 100
    assert sum(depth.values()) == 1        # listing 200's 50% cut excluded

    top_ids = [t["cl_post_id"] for t in r["biggest_active_cuts"]]
    assert top_ids == [100]                # hidden listing never surfaces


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
