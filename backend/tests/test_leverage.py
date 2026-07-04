"""Unit tests for the pure leverage model (no DB): each component's null paths,
the tier thresholds, and the insufficient_data rule."""
from __future__ import annotations

from sfrentals import leverage as L


def base(**over) -> dict:
    """Inputs that alone yield 'limited' (0 points): well-sampled comps, priced
    mid-bucket, sold roughly on-pace, no cuts, ungrouped."""
    args = dict(percentile=0.5, comp_n=10, dom=10,
                hood_median=10.0, hood_n=20, city_median=10.0, city_n=100,
                cut_count=0, total_cut_pct=None, group_size=1, group_days=5)
    args.update(over)
    return L.assess(**args)


# --- price_position --------------------------------------------------------

def test_price_position_null_below_min_sample():
    c = base(comp_n=L.COMP_MIN_SAMPLE - 1)["components"]["price_position"]
    assert c["percentile"] is None and c["n"] == L.COMP_MIN_SAMPLE - 1


def test_price_position_present_at_min_sample():
    c = base(comp_n=L.COMP_MIN_SAMPLE, percentile=0.9)["components"]["price_position"]
    assert c["percentile"] == 0.9 and c["n"] == L.COMP_MIN_SAMPLE


# --- market_time -----------------------------------------------------------

def test_market_time_prefers_neighborhood():
    c = base(dom=30, hood_median=10.0, hood_n=5,
             city_median=20.0, city_n=99)["components"]["market_time"]
    assert c["scope"] == "neighborhood" and c["ratio"] == 3.0 and c["norm_n"] == 5


def test_market_time_falls_back_citywide_when_hood_thin():
    c = base(dom=30, hood_median=10.0, hood_n=L.NORM_MIN_SAMPLE - 1,
             city_median=20.0, city_n=50)["components"]["market_time"]
    assert c["scope"] == "citywide" and c["ratio"] == 1.5 and c["norm_median"] == 20.0


def test_market_time_null_when_both_thin():
    c = base(hood_n=1, city_n=2)["components"]["market_time"]
    assert c["ratio"] is None and c["scope"] is None and c["norm_median"] is None


def test_market_time_null_when_norm_below_credibility_floor():
    # Well-sampled bucket but median < MIN_CREDIBLE_NORM_DAYS = young-tracker artifact.
    c = base(dom=1, hood_median=0.4, hood_n=20)["components"]["market_time"]
    assert c["ratio"] is None and c["scope"] is None


def test_low_norm_same_tier_as_absent_norm():
    # 1-day listing vs 0.4-day norm was previously "moderate" (ratio 2.5); must now
    # equal the no-norm tier (only cuts/repost/competition active).
    low_norm = base(dom=1, hood_median=0.4, hood_n=20)
    no_norm  = base(dom=1, hood_n=1, city_n=1)
    assert low_norm["tier"] == no_norm["tier"]


# --- cuts ------------------------------------------------------------------

def test_cuts_clamps_net_raise_to_zero():
    c = base(cut_count=0, total_cut_pct=0.03)["components"]["cuts"]
    assert c["count"] == 0 and c["cumulative_pct"] == 0.0


def test_cuts_reports_net_decrease():
    c = base(cut_count=2, total_cut_pct=-0.08)["components"]["cuts"]
    assert c["count"] == 2 and c["cumulative_pct"] == -0.08


# --- insufficient_data -----------------------------------------------------

def test_insufficient_when_both_anchors_null():
    # thin comps (no percentile) AND thin norms (no ratio) -> only 3 informative.
    r = base(comp_n=2, hood_n=1, city_n=1)
    assert r["tier"] is None and r["reason"] == "insufficient_data"


def test_one_anchor_enough_to_grade():
    # thin comps but a usable norm -> 4 informative, gradable.
    r = base(comp_n=2, hood_n=20, city_n=99)
    assert r["tier"] is not None and r["reason"] is None


# --- tier thresholds -------------------------------------------------------

def test_limited_zero_points():
    assert base()["tier"] == "limited"


def test_moderate_single_point_any_cut():
    assert base(cut_count=1)["tier"] == "moderate"


def test_stale_point_boundary():
    # ratio must EXCEED STALE_RATIO, not merely equal it.
    assert base(dom=15, hood_median=10.0)["tier"] == "limited"        # 1.5, no point
    assert base(dom=16, hood_median=10.0)["tier"] == "moderate"       # 1.6 > 1.5


def test_overpriced_needs_competition():
    hi = dict(percentile=0.9, comp_n=L.COMPETITION_HI)
    assert base(**hi)["tier"] == "moderate"                           # gets the point
    thin = dict(percentile=0.9, comp_n=L.COMPETITION_HI - 1)
    assert base(**thin)["tier"] == "limited"                         # too few comps


def test_strong_needs_three_points():
    # cut (1) + depth >=5% (1) + stale ratio (1) = 3 -> strong.
    r = base(cut_count=1, total_cut_pct=-0.06, dom=30, hood_median=10.0)
    assert r["tier"] == "strong"


def test_two_points_is_moderate():
    r = base(cut_count=1, total_cut_pct=-0.06)   # any-cut + depth = 2 points
    assert r["tier"] == "moderate"


# --- methodology (single source of truth) ----------------------------------

def test_methodology_sources_constants():
    m = L.methodology()
    assert {c["name"] for c in m["components"]} == {
        "price_position", "market_time", "cuts", "repost_persistence", "competition"}
    assert m["tiers"]["strong_min_points"] == L.STRONG_MIN_POINTS
    assert m["components"][1]["thresholds"]["stale_ratio"] == L.STALE_RATIO
    assert m["components"][0]["thresholds"]["min_sample"] == L.COMP_MIN_SAMPLE
