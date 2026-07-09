"""Second-look sweep tests (DESIGN §5): band candidate selection, LLM band
re-review, scam-ring condemnation, auto-exoneration, and pipeline ordering.
DB-marked + a fake Backend (no live LLM). Require the compose `db` service."""
from __future__ import annotations

import dataclasses

import pytest

from sfrentals import persist, sweep
from sfrentals.api import queries
from sfrentals.geo import neighborhoods
from sfrentals.models import ParsedListing, Verdict
from sfrentals.scam import fingerprint, llm, rules
from sfrentals.scraper import repost

pytestmark = pytest.mark.db

# Distinct SF neighborhoods used across tests (Mission vs FiDi).
HOOD_A = (37.7749, -122.4194)
HOOD_B = (37.7946, -122.3999)

_LONG_BODY = (
    "Charming 1BR near Dolores Park. Renovated kitchen with stainless steel "
    "appliances, sunny south-facing windows, refinished hardwood floors, in-unit "
    "laundry, walk-in closet, close to BART and the J-Church line. No pets.")


def mk(pid=1, price=3000, beds=1, lat=HOOD_A[0], lng=HOOD_A[1],
       title="Sunny 1BR", body="hardwood floors quiet street") -> ParsedListing:
    return ParsedListing(cl_post_id=pid, subarea="sfc", url=f"u/{pid}", title=title,
                         body=body, price=price, beds=beds, baths=1.0, sqft=650,
                         lat=lat, lng=lng, image_count=4)


def _persist(db, listing):
    """Persist as the pipeline does, INCLUDING the body simhash (the ring pass
    needs it)."""
    hood = neighborhoods.resolve(db, listing.lat, listing.lng)
    sig = repost.signature(listing.lat, listing.lng, listing.title, listing.body)
    group = persist.match_repost_group(db, sig, listing.price, listing.beds)
    bsh = fingerprint.simhash64(listing.body or "")
    persist.upsert_listing(db, listing, hood, sig, group, bsh, [])
    return sig


def _ungroup(db):
    """mk()'s default body/coords are identical across 'distinct' comp rows,
    which real repost-matching now correctly collapses into one group. Null it
    so each synthetic comp counts as its own physical unit, as intended."""
    db.execute("UPDATE listings SET repost_group_id = NULL")


def _ids(db):
    return [r[0] for r in sweep._band_candidates(db)]


def _bands(db):
    return {r[0]: r[-2] for r in sweep._band_candidates(db)}  # id -> band code


class FakeBackend:
    """Stand-in stage-2 Backend: returns a preset LLMVerdict per cl_post_id and
    records the batch it was handed (to assert who reached the LLM)."""

    def __init__(self, verdicts: dict[int, llm.LLMVerdict]):
        self._v = verdicts
        self.seen: list[int] = []

    def classify(self, ctxs):
        self.seen = [c.listing.cl_post_id for c in ctxs]
        return [self._v[c.listing.cl_post_id] for c in ctxs]


def _scam(reason="below_market_generic"):
    return llm.LLMVerdict("scam", 0.85, reason)


def _clean(confidence=0.9):
    return llm.LLMVerdict("clean", confidence, "looks_fine")


# --- band candidate selection ----------------------------------------------

def test_hood_ambiguous_band_selected(db):
    # Mature hood bucket (median 3000); candidate at ~33% of median lands in the
    # (25%, 40%) ambiguous band → LLM, tagged 'below_market_review'.
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=1000, beds=1))
    _ungroup(db)
    assert _ids(db) == [99]
    assert _bands(db)[99] == "below_market_review"


def test_extreme_tier_goes_to_autohide_not_llm(db):
    # <= 25% of the hood median is the deterministic auto-hide's job, never the
    # LLM band.
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=700, beds=1))  # <= 25% * 3000
    _ungroup(db)
    assert 99 not in _ids(db)
    assert persist.regate_below_market(db) == [99]


def test_regate_below_market_trimmed_median_resists_low_outlier_poisoning(db):
    # A repost ring seeds the bucket with 6 scam-priced posts spread $700-750
    # (a MAJORITY of the raw bucket) alongside 6 genuinely-priced units that
    # happen to share one exact price ($3000 -- a landlord listing several
    # identical units). The PLAIN median collapses to $750 (the scam
    # cluster's own top edge), so the ring's next post at $745 looks like
    # ~99% of "median" and evades the reject factor entirely. The WINSORIZED
    # [p10, p90] median instead treats the ring's spread-out low prices as
    # the outliers (excluded by p10), keeps the tied $3000 cluster (all
    # within [p10, p90]), and lands at $3000. Reject factor (25%) is $750, so
    # the trimmed median catches $745 (which the collapsed plain median of
    # $750 would have missed entirely -- 745 is ~99% of THAT median) AND the
    # whole $700-750 scam cluster it rode in on, in one pass.
    for i, price in enumerate([700, 710, 720, 730, 740, 750]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    for i in range(6):
        _persist(db, mk(pid=50 + i, price=3000, beds=1))
    _persist(db, mk(pid=99, price=745, beds=1))
    _ungroup(db)
    assert sorted(persist.regate_below_market(db)) == [1, 2, 3, 4, 5, 6, 99]


# --- citywide soft-floor reject tier (regate_below_market_citywide) --------

def test_regate_below_market_citywide_hides_deep_discount_in_thin_hood(db):
    # Mature citywide 2BR bucket (8 comps, hood_b), thin hood_a bucket for the
    # candidate -- below 45% of the trimmed citywide median is scam bait
    # regardless of hood, so this pass catches it even though the hood-tier
    # regate_below_market never runs against a citywide comp.
    for i, price in enumerate([3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500]):
        _persist(db, mk(pid=100 + i, price=price, beds=2, lat=HOOD_B[0], lng=HOOD_B[1]))
    _persist(db, mk(pid=99, price=1500, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))  # ~36% of 4150
    _ungroup(db)
    assert persist.regate_below_market_citywide(db) == [99]
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=99"
    ).fetchone()[0] == "below_market_citywide_scam"


def test_regate_below_market_citywide_boundary_at_exactly_reject_factor(db):
    # 10 identical comps -- the 2 far-below boundary listings fall entirely
    # outside [p10, p90] and get trimmed out, leaving a trivial, unambiguous
    # $4,000 median (no interpolation) so the 45% boundary ($1,800) lands on
    # a whole dollar for an exact-equality test.
    for i in range(10):
        _persist(db, mk(pid=100 + i, price=4000, beds=2, lat=HOOD_B[0], lng=HOOD_B[1]))
    _persist(db, mk(pid=90, price=1800, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))  # == 45% * 4000
    _persist(db, mk(pid=91, price=1799, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))  # just under
    _ungroup(db)
    assert persist.regate_below_market_citywide(db) == [91]  # strict '<' -- exactly 45% survives


def test_exoneration_below_market_citywide_scam_stays_when_still_extreme(db):
    for i, price in enumerate([3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500]):
        _persist(db, mk(pid=100 + i, price=price, beds=2, lat=HOOD_B[0], lng=HOOD_B[1]))
    _persist(db, mk(pid=99, price=1500, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))
    _ungroup(db)
    persist.hide_listings(db, [99], "below_market_citywide_scam")
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 99) is not None


def test_exoneration_below_market_citywide_scam_unhidden_when_price_recovers(db):
    for i, price in enumerate([3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500]):
        _persist(db, mk(pid=100 + i, price=price, beds=2, lat=HOOD_B[0], lng=HOOD_B[1]))
    _persist(db, mk(pid=99, price=1500, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))
    _ungroup(db)
    persist.hide_listings(db, [99], "below_market_citywide_scam")
    # Price recovers to ~60% of the ~4150 citywide median -- the price fact
    # the hide was based on is gone.
    db.execute("UPDATE listings SET price = 2500 WHERE cl_post_id = 99")
    assert sweep.exonerate_hidden(db) == [99]
    assert _hidden_at(db, 99) is None
    assert db.execute(
        "SELECT exonerated_at FROM listings WHERE cl_post_id=99"
    ).fetchone()[0] is not None


def test_citywide_band_selected_when_hood_thin(db):
    # Thin hood_a 2BR bucket (< COMP_MIN_SAMPLE) but a mature citywide 2BR
    # bucket → the citywide band catches an ask in [45%, 65%) of citywide (a
    # price too deep for regate_below_market_citywide's own reject band --
    # that pass has already claimed anything below 45%).
    for i, price in enumerate([4000, 4100]):  # 2 comps → hood_a stays thin
        _persist(db, mk(pid=i + 1, price=price, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))
    for i, price in enumerate([3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500]):
        _persist(db, mk(pid=100 + i, price=price, beds=2, lat=HOOD_B[0], lng=HOOD_B[1]))
    _persist(db, mk(pid=99, price=2200, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))  # ~53% of citywide
    _ungroup(db)
    assert 99 in _ids(db)
    assert _bands(db)[99] == "below_market_citywide"


def test_seven_day_ttl_skips_recent_review(db):
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=1000, beds=1))
    _ungroup(db)
    db.execute("UPDATE listings SET llm_regated_at = now() WHERE cl_post_id = 99")
    assert 99 not in _ids(db)
    db.execute("UPDATE listings SET llm_regated_at = now() - interval '8 days' "
               "WHERE cl_post_id = 99")
    assert 99 in _ids(db)  # TTL lapsed → eligible again


def test_cap_and_oldest_first_ordering(db, monkeypatch):
    monkeypatch.setattr(sweep, "settings",
                        dataclasses.replace(sweep.settings, regate_batch_cap=2))
    # A wide, tightly-clustered comp set (not just 4) so the trimmed [p10, p90]
    # gate median stays anchored near ~3000 even with 3 low-price candidates
    # sitting in the same bucket -- otherwise their own 1000s would be a large
    # enough share of a tiny bucket to survive trimming and drag the median
    # down with them, pulling 91/92/93 out of the below-market band entirely.
    for i, price in enumerate(range(2900, 3200, 10)):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    for pid in (91, 92, 93):
        _persist(db, mk(pid=pid, price=1000, beds=1))
    _ungroup(db)
    # Make 93 the oldest, then 92, then 91.
    db.execute("UPDATE listings SET first_seen = now() - interval '3 days' WHERE cl_post_id = 93")
    db.execute("UPDATE listings SET first_seen = now() - interval '2 days' WHERE cl_post_id = 92")
    db.execute("UPDATE listings SET first_seen = now() - interval '1 days' WHERE cl_post_id = 91")
    assert _ids(db) == [93, 92]  # cap honored, oldest first


def test_hidden_and_delisted_excluded(db):
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=97, price=1000, beds=1))  # hidden
    _persist(db, mk(pid=98, price=1000, beds=1))  # delisted
    _persist(db, mk(pid=99, price=1000, beds=1))  # visible active
    _ungroup(db)
    persist.hide_listings(db, [97], "below_market_scam")
    persist.delist(db, {98: "expired"})
    assert _ids(db) == [99]


def test_dup_driven_candidate_enters_review_at_plausible_price(db):
    # Mature hood_a 1BR bucket so the below-market band sits well below this pair.
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    # Same coords + body -> real repost_group, at a >FARM_PRICE_SPREAD spread
    # (the live incident's shape) -- but BOTH prices are plausible, nowhere
    # near the below-market band, so only the new dup-driven source catches it.
    _persist(db, mk(pid=80, price=3050, beds=1, body=_LONG_BODY))
    _persist(db, mk(pid=81, price=3600, beds=1, body=_LONG_BODY))  # links to 80's group
    db.execute("UPDATE listings SET repost_group_id = NULL WHERE cl_post_id <> ALL(%s)",
              ([80, 81],))
    ids = _ids(db)
    assert 80 in ids and 81 in ids
    bands = _bands(db)
    assert bands[80] == "dup_corroborated_review"
    assert bands[81] == "dup_corroborated_review"


def test_dup_driven_candidate_respects_ttl_and_cap(db, monkeypatch):
    monkeypatch.setattr(sweep, "settings",
                        dataclasses.replace(sweep.settings, regate_batch_cap=1))
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=1000, beds=1))  # older below-market candidate
    _persist(db, mk(pid=80, price=3050, beds=1, body=_LONG_BODY))
    _persist(db, mk(pid=81, price=3600, beds=1, body=_LONG_BODY))  # links to 80's group
    db.execute("UPDATE listings SET repost_group_id = NULL WHERE cl_post_id <> ALL(%s)",
              ([80, 81],))
    db.execute("UPDATE listings SET first_seen = now() - interval '2 days' WHERE cl_post_id = 99")
    # Same governor as the price band: cap=1 keeps only the oldest across BOTH
    # sources combined.
    assert _ids(db) == [99]
    # TTL: a dup candidate reviewed recently is skipped like any other row.
    monkeypatch.setattr(sweep, "settings",
                        dataclasses.replace(sweep.settings, regate_batch_cap=20))
    db.execute("UPDATE listings SET llm_regated_at = now() WHERE cl_post_id = 80")
    ids = _ids(db)
    assert 80 not in ids and 81 in ids
    db.execute("UPDATE listings SET llm_regated_at = now() - interval '8 days' "
               "WHERE cl_post_id = 80")
    assert 80 in _ids(db)  # TTL lapsed → eligible again


# --- LLM band review --------------------------------------------------------

def _band_fixture(db):
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=1000, beds=1))
    _ungroup(db)


def test_llm_scam_verdict_hides_with_reason_and_ledger(db):
    _band_fixture(db)
    backend = FakeBackend({99: _scam("below_market_generic")})
    assert sweep.llm_band_review(db, backend) == (1, 1, 0)
    hidden_at, hidden_reason, regated = db.execute(
        "SELECT hidden_at, hidden_reason, llm_regated_at FROM listings WHERE cl_post_id=99"
    ).fetchone()
    assert hidden_at is not None and hidden_reason == "below_market_generic"
    assert regated is not None  # reviewed → stamped
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=99"
    ).fetchone() == ("retro", "below_market_generic")


def test_llm_clean_verdict_stays_visible_and_stamped(db):
    _band_fixture(db)
    backend = FakeBackend({99: _clean()})
    assert sweep.llm_band_review(db, backend) == (1, 0, 0)
    hidden_at, regated = db.execute(
        "SELECT hidden_at, llm_regated_at FROM listings WHERE cl_post_id=99").fetchone()
    assert hidden_at is None and regated is not None  # visible, but won't re-queue for 7d


def test_llm_failopen_stays_visible_and_unstamped_for_re_review(db):
    # An LLM outage (fail-open needs_review) leaves the row visible but must NOT
    # stamp llm_regated_at — else a broken gate would defer the row's real
    # re-review by the full 7-day TTL. It re-enters the band next cycle instead,
    # and the fail-open is counted (→ 'degraded' run upstream).
    _band_fixture(db)
    backend = FakeBackend({99: llm.FAILOPEN})
    assert sweep.llm_band_review(db, backend) == (1, 0, 1)
    hidden_at, regated = db.execute(
        "SELECT hidden_at, llm_regated_at FROM listings WHERE cl_post_id=99").fetchone()
    assert hidden_at is None and regated is None  # unstamped
    assert _ids(db) == [99]  # re-queued for the next cycle's re-review


def test_llm_lowconf_clean_stays_unstamped_within_ttl_window(db):
    # Below settings.scam_lowconf_threshold (0.5): a shaky clean is left
    # unstamped like a fail-open, so it re-enters review next cycle rather than
    # waiting the full 7-day TTL — as long as the listing is still within one
    # TTL window of first_seen (the churn guard).
    _band_fixture(db)
    backend = FakeBackend({99: _clean(confidence=0.3)})
    assert sweep.llm_band_review(db, backend) == (1, 0, 0)
    hidden_at, regated = db.execute(
        "SELECT hidden_at, llm_regated_at FROM listings WHERE cl_post_id=99").fetchone()
    assert hidden_at is None and regated is None  # unstamped
    assert _ids(db) == [99]  # re-queued for the next cycle


def test_llm_highconf_clean_stamps_normally(db):
    _band_fixture(db)
    backend = FakeBackend({99: _clean(confidence=0.9)})
    assert sweep.llm_band_review(db, backend) == (1, 0, 0)
    regated = db.execute(
        "SELECT llm_regated_at FROM listings WHERE cl_post_id=99").fetchone()[0]
    assert regated is not None  # confident clean → holds for the TTL


def test_llm_lowconf_clean_churn_guard_stamps_after_ttl_window(db):
    # A listing already older than the TTL has had its fast-reentry chances —
    # the guard falls back to the normal stamped cadence so a persistently
    # low-confidence row can't churn the LLM every cycle forever.
    _band_fixture(db)
    db.execute("UPDATE listings SET first_seen = now() - interval '8 days' "
               "WHERE cl_post_id = 99")
    backend = FakeBackend({99: _clean(confidence=0.3)})
    assert sweep.llm_band_review(db, backend) == (1, 0, 0)
    hidden_at, regated = db.execute(
        "SELECT hidden_at, llm_regated_at FROM listings WHERE cl_post_id=99").fetchone()
    assert hidden_at is None and regated is not None  # guard kicked in → stamped


# --- scam-ring condemnation -------------------------------------------------

def _flag(db, pid):
    persist.hide_listings(db, [pid], "cl_flagged")


def test_ring_condemns_different_hood_sibling(db):
    _persist(db, mk(pid=1, price=4000, beds=2, body=_LONG_BODY))
    _flag(db, 1)  # CL ground-truth scam
    # Same body, different hood + price → template-farm sibling.
    _persist(db, mk(pid=2, price=1585, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body=_LONG_BODY))
    assert sweep.condemn_scam_rings(db) == [(1, 2)]
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=2").fetchone()[0] == "scam_ring_cl"


def test_ring_condemns_farm_shaped_group_sibling(db):
    # The live incident's exact shape: same repost_group (both currently active
    # → CONCURRENT), one hood, $510 spread -- price spread alone must suffice
    # (no second hood needed). Guardrail (a) no longer flat-skips this.
    _persist(db, mk(pid=1, price=2245, beds=2, body=_LONG_BODY))
    _persist(db, mk(pid=2, price=2755, beds=2, body=_LONG_BODY))  # links to group
    _flag(db, 1)
    assert sweep.condemn_scam_rings(db) == [(1, 2)]
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=2").fetchone()[0] == "scam_ring_group"


def test_ring_skips_sequential_relist_group_sibling(db):
    # Same repost_group, same hood, same price -- but SEQUENTIAL: pid 1's
    # active window ended well before pid 2 posted (different calendar days,
    # no overlap), the textbook "same unit relisted later" case. Guardrail (a)
    # still skips a relist-shaped group.
    _persist(db, mk(pid=1, price=4000, beds=2, body=_LONG_BODY))
    db.execute(
        "UPDATE listings SET posted_at = now() - interval '20 days', "
        "first_seen = now() - interval '20 days', "
        "delisted_at = now() - interval '10 days' WHERE cl_post_id = 1")
    _persist(db, mk(pid=2, price=4000, beds=2, body=_LONG_BODY))  # links to group
    db.execute(
        "UPDATE listings SET posted_at = now() - interval '2 days', "
        "first_seen = now() - interval '2 days' WHERE cl_post_id = 2")
    _flag(db, 1)
    assert sweep.condemn_scam_rings(db) == []
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=2").fetchone()[0] is None


def test_ring_fanout_cap_limits_siblings_per_seed(db, monkeypatch):
    monkeypatch.setattr(sweep, "settings",
                        dataclasses.replace(sweep.settings, ring_condemn_cap=1))
    _persist(db, mk(pid=1, price=4000, beds=2, body=_LONG_BODY))
    _flag(db, 1)
    _persist(db, mk(pid=2, price=1585, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body=_LONG_BODY))
    _persist(db, mk(pid=3, price=1600, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body=_LONG_BODY))
    condemned = sweep.condemn_scam_rings(db)
    assert len(condemned) == 1  # cap honored even though both 2 and 3 qualify
    hidden_ids = {hid for _, hid in condemned}
    survivor = ({2, 3} - hidden_ids).pop()
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=%s", (survivor,)
    ).fetchone()[0] is None


def test_ring_skips_same_hood_same_price_sibling(db):
    # Different repost identity but same hood AND price → repost-chain, not a
    # ring: guardrail (b). Give it a distinct geohash-independent title so it
    # does not join the repost group, isolating the price/hood guard.
    _persist(db, mk(pid=1, price=4000, beds=2, lat=HOOD_A[0], lng=HOOD_A[1],
                    body=_LONG_BODY))
    _flag(db, 1)
    _persist(db, mk(pid=2, price=4000, beds=2, lat=HOOD_A[0], lng=HOOD_A[1],
                    body=_LONG_BODY))
    # Force distinct repost groups so only the hood/price guard can fire.
    db.execute("UPDATE listings SET repost_group_id = gen_random_uuid() WHERE cl_post_id=2")
    assert sweep.condemn_scam_rings(db) == []
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=2").fetchone()[0] is None


def test_ring_ignores_unrelated_body(db):
    _persist(db, mk(pid=1, price=4000, beds=2, body=_LONG_BODY))
    _flag(db, 1)
    _persist(db, mk(pid=2, price=1585, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body="Large backyard, garage parking, updated bathrooms, "
                         "dishwasher, close to Ocean Beach, washer dryer included, "
                         "quiet cul-de-sac, pet friendly, solar panels installed."))
    assert sweep.condemn_scam_rings(db) == []
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=2").fetchone()[0] is None


# --- fast-delist + below-market ring seeding --------------------------------

def _citywide_2br_bucket(db):
    """8 mature 2BR comps (~$4,150 trimmed median) so BELOW_MARKET_CITYWIDE_
    FACTOR (65%) has a real citywide median to gate the fast-delist seed
    source against. Ungroups just these rows (mk()'s identical default body/
    coords would otherwise real-match them into one repost_group, collapsing
    the dedup count under COMP_CITYWIDE_MIN_SAMPLE) -- scoped by cl_post_id so
    it never touches a test's own seed/sibling grouping."""
    for i, price in enumerate([3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500]):
        _persist(db, mk(pid=300 + i, price=price, beds=2, lat=HOOD_B[0], lng=HOOD_B[1]))
    db.execute("UPDATE listings SET repost_group_id = NULL WHERE cl_post_id >= 300")


def _fast_delist(db, pid, hours_to_delist):
    db.execute(
        "UPDATE listings SET posted_at = now() - make_interval(hours => %s), "
        "first_seen = now() - make_interval(hours => %s), "
        "delisted_at = now() - interval '5 minutes' WHERE cl_post_id = %s",
        (hours_to_delist, hours_to_delist, pid))


def test_ring_fastdelist_seed_condemns_live_sibling(db):
    # Fast (<24h) delist AND below 65% of the mature citywide median -- the
    # corroborated seed -- condemns a still-live near-dup sibling.
    _citywide_2br_bucket(db)
    _persist(db, mk(pid=1, price=2000, beds=2, body=_LONG_BODY))  # ~48% of ~4150
    _fast_delist(db, 1, hours_to_delist=6)
    _persist(db, mk(pid=2, price=4000, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body=_LONG_BODY))
    assert sweep.condemn_scam_rings(db) == [(1, 2)]
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=2"
    ).fetchone()[0] == "scam_ring_fastdelist"


def test_ring_fastdelist_at_market_row_does_not_seed(db):
    # Fast delist alone, priced AT market -- the below-market corroboration
    # gate is missing, so this must NOT seed a condemnation.
    _citywide_2br_bucket(db)
    _persist(db, mk(pid=1, price=4000, beds=2, body=_LONG_BODY))  # ~96% of ~4150
    _fast_delist(db, 1, hours_to_delist=6)
    _persist(db, mk(pid=2, price=4000, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body=_LONG_BODY))
    assert sweep.condemn_scam_rings(db) == []
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=2").fetchone()[0] is None


def test_ring_slow_delist_below_market_row_does_not_seed(db):
    # Below-market, but delisted well outside the fast window -- the
    # fast-delist gate is missing, so this must NOT seed a condemnation.
    _citywide_2br_bucket(db)
    _persist(db, mk(pid=1, price=2000, beds=2, body=_LONG_BODY))
    _fast_delist(db, 1, hours_to_delist=72)  # 3 days -- not fast
    _persist(db, mk(pid=2, price=4000, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body=_LONG_BODY))
    assert sweep.condemn_scam_rings(db) == []
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=2").fetchone()[0] is None


def test_ring_cl_flagged_seed_unaffected_by_fastdelist_source(db):
    # No-regression check: the pre-existing cl_flagged seed source still
    # condemns correctly now that condemn_scam_rings unions in the
    # fast-delist source.
    _persist(db, mk(pid=1, price=4000, beds=2, body=_LONG_BODY))
    _flag(db, 1)
    _persist(db, mk(pid=2, price=1585, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body=_LONG_BODY))
    assert sweep.condemn_scam_rings(db) == [(1, 2)]
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=2"
    ).fetchone()[0] == "scam_ring_cl"


def test_ring_fastdelist_skips_sequential_relist_group_sibling(db):
    # Same guardrail (a) as the cl_flagged source: same repost_group, same
    # hood, same price, but SEQUENTIAL (pid 1's active window ends well
    # before pid 2 posts, no overlap, different calendar days) -- relist-
    # shaped groups keep the skip regardless of seed provenance.
    _citywide_2br_bucket(db)
    _persist(db, mk(pid=1, price=2000, beds=2, body=_LONG_BODY))
    db.execute(
        "UPDATE listings SET posted_at = now() - interval '10 days', "
        "first_seen = now() - interval '10 days', "
        "delisted_at = now() - interval '9 days 18 hours' "  # 6h window, fast
        "WHERE cl_post_id = 1")
    _persist(db, mk(pid=2, price=2000, beds=2, body=_LONG_BODY))  # links to group
    db.execute(
        "UPDATE listings SET posted_at = now() - interval '2 days', "
        "first_seen = now() - interval '2 days' WHERE cl_post_id = 2")
    assert sweep.condemn_scam_rings(db) == []
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=2").fetchone()[0] is None


# --- pipeline ordering ------------------------------------------------------

def test_sweep_orders_cheap_passes_before_llm(db):
    # Mature hood_a 2BR comps + a mature citywide 2BR bucket.
    for i, price in enumerate([4000, 4100, 4200, 4300]):
        _persist(db, mk(pid=i + 1, price=price, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))
    for i, price in enumerate([3800, 3900, 4000, 4100, 4200, 4300, 4400, 4500]):
        _persist(db, mk(pid=100 + i, price=price, beds=2, lat=HOOD_B[0], lng=HOOD_B[1]))
    # Auto-hide victim: <= 25% of hood_a median.
    _persist(db, mk(pid=50, price=900, beds=2, lat=HOOD_A[0], lng=HOOD_A[1]))
    # Ring victim: CL-flagged sibling, different hood, also a band candidate.
    _persist(db, mk(pid=60, price=4000, beds=2, lat=HOOD_A[0], lng=HOOD_A[1],
                    body=_LONG_BODY))
    _flag(db, 60)
    # Price bumped to $2,585 (was $1,585) so this stays above the per-bed
    # $2,000 floor -- it must reach ring condemnation, not regate_below_floor.
    _persist(db, mk(pid=61, price=2585, beds=2, lat=HOOD_B[0], lng=HOOD_B[1],
                    body=_LONG_BODY))  # ring sibling of 60 AND citywide band
    # Genuine survivor that should reach the LLM (thin hood → citywide band).
    _persist(db, mk(pid=70, price=1585, beds=1, lat=HOOD_A[0], lng=HOOD_A[1]))
    for i, price in enumerate([3000, 3100, 3200, 3300, 3400, 3500, 3600, 3700]):
        _persist(db, mk(pid=200 + i, price=price, beds=1, lat=HOOD_B[0], lng=HOOD_B[1]))
    # Ungroup the plain comp/candidate rows (identical default body/coords per
    # hood would otherwise real-match into one group); pid 60/61 keep their
    # distinct _LONG_BODY-based signature — this test's actual ring evidence.
    db.execute(
        "UPDATE listings SET repost_group_id = NULL WHERE cl_post_id <> ALL(%s)",
        ([60, 61],),
    )

    backend = FakeBackend({70: _clean()})
    res = sweep.run_sweep(db, backend)

    assert res.auto_hidden == 1 and res.ring_hidden == 1
    # The auto-hide victim (50) and ring victim (61) never reach the LLM batch.
    assert 50 not in backend.seen and 61 not in backend.seen
    assert backend.seen == [70]
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=61").fetchone()[0] == "scam_ring_cl"
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=50").fetchone()[0] == "below_market_scam"


# --- auto-exoneration (DESIGN §6) -------------------------------------------

def _hidden_at(db, pid):
    return db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=%s", (pid,)).fetchone()[0]


def _set_hidden_at(db, pid, days_ago):
    db.execute(
        "UPDATE listings SET hidden_at = now() - make_interval(days => %s) "
        "WHERE cl_post_id = %s", (days_ago, pid))


def _set_recheck(db, pid, outcome, days_ago):
    db.execute(
        "UPDATE listings SET hidden_recheck_outcome = %s, "
        "hidden_rechecked_at = now() - make_interval(days => %s) "
        "WHERE cl_post_id = %s", (outcome, days_ago, pid))


@pytest.mark.parametrize("reason", ["cl_flagged", "scam_ring_cl", "scam_ring_group"])
def test_exoneration_never_class_stays_hidden(db, reason):
    _persist(db, mk(pid=1, price=3000))
    persist.hide_listings(db, [1], reason)
    _set_hidden_at(db, 1, 60)
    _set_recheck(db, 1, "live", 39)  # would clear the LLM/band bar otherwise
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 1) is not None


def test_exoneration_flagged_recheck_blocks_any_reason(db):
    # A recheck-confirmed 'flagged' outcome is ground truth regardless of the
    # ORIGINAL hidden_reason -- even an LLM/band hide stays hidden.
    _persist(db, mk(pid=1, price=3000))
    persist.hide_listings(db, [1], "below_market_generic")
    _set_hidden_at(db, 1, 60)
    _set_recheck(db, 1, "flagged", 39)
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 1) is not None


def test_exoneration_below_market_scam_stays_when_still_extreme(db):
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=700, beds=1))  # <= 25% * 3000
    _ungroup(db)
    persist.hide_listings(db, [99], "below_market_scam")
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 99) is not None


def test_exoneration_below_market_scam_unhidden_when_median_moves(db):
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=700, beds=1))  # <= 25% * 3000 at hide time
    _ungroup(db)
    persist.hide_listings(db, [99], "below_market_scam")
    # Median falls to ~925 -- 700 is no longer <= 25% of it (231.25): the
    # price fact the hide was based on is gone.
    for pid, price in zip([1, 2, 3, 4], [900, 950, 850, 1000]):
        db.execute("UPDATE listings SET price = %s WHERE cl_post_id = %s", (price, pid))
    assert sweep.exonerate_hidden(db) == [99]
    assert _hidden_at(db, 99) is None
    assert db.execute(
        "SELECT exonerated_at FROM listings WHERE cl_post_id=99"
    ).fetchone()[0] is not None
    # Ledger row deleted -- unlike a plain unhide, exoneration must not leave
    # scam_rate double-counting this listing as both rejected and accepted.
    assert db.execute(
        "SELECT count(*) FROM rejected_listings WHERE cl_post_id=99"
    ).fetchone()[0] == 0


def test_exoneration_below_market_scam_unhidden_when_bucket_goes_thin(db):
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=700, beds=1))
    _ungroup(db)
    persist.hide_listings(db, [99], "below_market_scam")
    # Bucket drops below COMP_MIN_SAMPLE (and no citywide fallback exists
    # either) -- a thin/absent bucket never auto-hides, so the basis is gone.
    persist.delist(db, {1: "expired", 2: "expired", 3: "expired"})
    assert sweep.exonerate_hidden(db) == [99]
    assert _hidden_at(db, 99) is None


def test_exoneration_above_price_cap_stays_while_still_over(db):
    # A 'live' recheck outcome held well past EXONERATION_INNOCENCE_DAYS would
    # clear the generic LLM/band bar -- but an ultra-luxury listing that never
    # gets flagged just sits there live forever, so that must NOT be read as
    # innocence here: only the price fact itself clearing the cap can.
    _persist(db, mk(pid=1, price=9000, beds=1))  # cap is 8000 for 1BR
    persist.hide_listings(db, [1], "above_price_cap")
    _set_hidden_at(db, 1, 60)
    _set_recheck(db, 1, "live", 39)
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 1) is not None


def test_exoneration_above_price_cap_unhidden_when_price_drops(db):
    _persist(db, mk(pid=1, price=9000, beds=1))
    persist.hide_listings(db, [1], "above_price_cap")
    db.execute("UPDATE listings SET price = 5000 WHERE cl_post_id = 1")  # under the 1BR cap now
    assert sweep.exonerate_hidden(db) == [1]
    assert _hidden_at(db, 1) is None


def test_exoneration_below_price_floor_stays_while_still_under(db):
    # A 'live' recheck outcome held well past EXONERATION_INNOCENCE_DAYS would
    # clear the generic LLM/band bar -- but a scam-bait listing that never
    # gets flagged just sits there live forever, so that must NOT be read as
    # innocence here: only the price fact itself clearing the floor can.
    _persist(db, mk(pid=1, price=1395, beds=3))  # floor is 3000 for 3BR
    persist.hide_listings(db, [1], "below_price_floor")
    _set_hidden_at(db, 1, 60)
    _set_recheck(db, 1, "live", 39)
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 1) is not None


def test_exoneration_below_price_floor_unhidden_when_price_rises(db):
    _persist(db, mk(pid=1, price=1395, beds=3))
    persist.hide_listings(db, [1], "below_price_floor")
    db.execute("UPDATE listings SET price = 3000 WHERE cl_post_id = 1")  # at the 3BR floor now
    assert sweep.exonerate_hidden(db) == [1]
    assert _hidden_at(db, 1) is None


def test_exoneration_21d_live_unhides(db):
    _persist(db, mk(pid=1, price=3000))
    persist.hide_listings(db, [1], "below_market_generic")
    _set_hidden_at(db, 1, 21)
    _set_recheck(db, 1, "live", 0)
    assert sweep.exonerate_hidden(db) == [1]
    assert _hidden_at(db, 1) is None


def test_exoneration_20d_live_does_not_unhide(db):
    _persist(db, mk(pid=1, price=3000))
    persist.hide_listings(db, [1], "below_market_generic")
    _set_hidden_at(db, 1, 20)
    _set_recheck(db, 1, "live", 0)
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 1) is not None


def test_exoneration_expired_outcome_alone_does_not_unhide(db):
    # Absence of evidence (a patient scammer that just never got flagged) is
    # not proof of innocence, even long after hiding.
    _persist(db, mk(pid=1, price=3000))
    persist.hide_listings(db, [1], "below_market_generic")
    _set_hidden_at(db, 1, 60)
    _set_recheck(db, 1, "expired", 30)
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 1) is not None


def test_exoneration_cap_enforced(db, monkeypatch):
    monkeypatch.setattr(sweep, "settings",
                        dataclasses.replace(sweep.settings, exoneration_cap=2))
    for pid in (1, 2, 3):
        _persist(db, mk(pid=pid, price=3000))
        persist.hide_listings(db, [pid], "below_market_generic")
        _set_hidden_at(db, pid, 21)
        _set_recheck(db, pid, "live", 0)
    winners = sweep.exonerate_hidden(db)
    assert len(winners) == 2  # cap honored even though all 3 qualify
    still_hidden = {1, 2, 3} - set(winners)
    assert len(still_hidden) == 1
    assert _hidden_at(db, next(iter(still_hidden))) is not None


def test_exoneration_no_flapping_on_rehide(db):
    _persist(db, mk(pid=1, price=3000))
    persist.hide_listings(db, [1], "below_market_generic")
    _set_hidden_at(db, 1, 21)
    _set_recheck(db, 1, "live", 0)
    assert sweep.exonerate_hidden(db) == [1]
    assert _hidden_at(db, 1) is None

    # New signal re-hides it; even with fresh 21d-live evidence again, the
    # permanent exonerated_at marker keeps it from ever being auto-exonerated
    # a second time.
    persist.hide_listings(db, [1], "below_market_generic")
    _set_hidden_at(db, 1, 21)
    _set_recheck(db, 1, "live", 0)
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 1) is not None


def test_exoneration_keeps_gate_accuracy_and_scam_rate_consistent(db):
    _persist(db, mk(pid=1, price=3000))
    persist.hide_listings(db, [1], "below_market_generic")
    _set_hidden_at(db, 1, 21)
    _set_recheck(db, 1, "live", 0)

    before = queries.gate_accuracy(db, days=90)
    assert before["m2_hidden_non_flagged"] == 1

    assert sweep.exonerate_hidden(db) == [1]

    after = queries.gate_accuracy(db, days=90)
    # hidden_at is cleared -- the row drops out of the "currently hidden"
    # cohort entirely rather than lingering as a phantom count.
    assert after["m2_hidden_non_flagged"] == 0

    rate = queries.scam_rate(db, since=None)
    # Exoneration deletes the retro ledger row, so this listing is counted
    # exactly once (accepted), never as both accepted and rejected.
    assert rate["overall_rate"] == 0.0


# --- quarantine (DESIGN §6 bounded reversal for rule-stage hard rejects) ----

def _quarantine(db, pid, reason="implausible_price"):
    persist.record_rejected(db, pid, Verdict("reject", "rule", reason))
    persist.quarantine_listings(db, {pid: reason})


def test_quarantine_never_exoneration_eligible(db):
    # Positive-innocence evidence that would clear the LLM/band bar for an
    # ordinary hide must not spring a quarantine row -- it's ingest-reject
    # audit data awaiting its TTL purge, not a sweep hide with an appeal path.
    _persist(db, mk(pid=1, price=500))
    _quarantine(db, 1)
    _set_hidden_at(db, 1, 60)
    _set_recheck(db, 1, "live", 39)
    assert sweep.exonerate_hidden(db) == []
    assert _hidden_at(db, 1) is not None
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=1"
    ).fetchone()[0] == "quarantine:implausible_price"


def test_sweep_passes_skip_quarantined_rows(db):
    # Comps mature enough that regate_below_market would ordinarily catch this
    # price if the row were still visible -- it must stay untouched.
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _persist(db, mk(pid=99, price=500, beds=1))
    _quarantine(db, 99)
    _ungroup(db)

    res = sweep.run_sweep(db, FakeBackend({}))

    assert res.auto_hidden == 0 and res.ring_hidden == 0 and res.llm_reviewed == 0
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=99"
    ).fetchone()[0] == "quarantine:implausible_price"


# --- regate_over_cap: retro-hide already-accepted luxury-cap listings -------
# (commit 469897f added the per-bedroom cap to the ingest gate; these listings
# predate it and were never re-judged until this sweep.)

def test_regate_over_cap_hides_1br_over_cap(db):
    _persist(db, mk(pid=1, price=9000, beds=1))  # cap is 8000 for 1BR
    assert persist.regate_over_cap(db) == [1]
    hidden_at, delisted_at = db.execute(
        "SELECT hidden_at, delisted_at FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert hidden_at is not None and delisted_at is None  # soft-hidden, not delisted
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("retro", "above_price_cap")


def test_regate_over_cap_3br_ceiling_boundary(db):
    _persist(db, mk(pid=1, price=22000, beds=3))  # at the LUXURY_CAP_MAX ceiling
    _persist(db, mk(pid=2, price=23000, beds=3))  # over it
    assert persist.regate_over_cap(db) == [2]


def test_regate_over_cap_studio_boundary(db):
    _persist(db, mk(pid=1, price=8000, beds=0))  # studio at cap
    _persist(db, mk(pid=2, price=8500, beds=0))  # studio over cap
    assert persist.regate_over_cap(db) == [2]


def test_regate_over_cap_leaves_legit_listing_untouched(db):
    _persist(db, mk(pid=1, price=3200, beds=1))
    assert persist.regate_over_cap(db) == []
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=1"
    ).fetchone()[0] is None


# --- regate_over_cap SQL vs. scam.rules.luxury_price_cap parity -------------
# regate.py hand-derives the same LEAST/GREATEST shape in SQL rather than
# calling luxury_price_cap directly (no cross-language function call), so the
# two formulas could silently drift. Pin them equal, beds=None included (the
# `beds or 1` / COALESCE(beds, 1) null-floor) and a high value that trips the
# LUXURY_CAP_MAX clamp, so both branches of both formulas are exercised.
@pytest.mark.parametrize("beds", [None, 0, 1, 2, 3, 50])
def test_regate_over_cap_sql_matches_luxury_price_cap(db, beds):
    sql_value = db.execute(
        """
        SELECT LEAST(%(cap_max)s,
                    GREATEST(COALESCE(%(beds)s::smallint, 1), 1) * %(cap_per_bed)s)
        """,
        {"cap_max": rules.LUXURY_CAP_MAX, "cap_per_bed": rules.LUXURY_CAP_PER_BED,
         "beds": beds},
    ).fetchone()[0]
    assert sql_value == rules.luxury_price_cap(beds)


# --- regate_below_floor: retro-hide already-accepted under-floor listings ---
# (this commit added the per-bedroom floor to the ingest gate; these listings
# predate it and were never re-judged until this sweep.)

def test_regate_below_floor_hides_3br_under_floor(db):
    _persist(db, mk(pid=1, price=1395, beds=3))  # floor is 3000 for 3BR; the real example
    assert persist.regate_below_floor(db) == [1]
    hidden_at, delisted_at = db.execute(
        "SELECT hidden_at, delisted_at FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert hidden_at is not None and delisted_at is None  # soft-hidden, not delisted
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("retro", "below_price_floor")


def test_regate_below_floor_2br_boundary(db):
    _persist(db, mk(pid=1, price=1999, beds=2))  # under the $2,000 floor
    _persist(db, mk(pid=2, price=2000, beds=2))  # at the floor
    assert persist.regate_below_floor(db) == [1]


def test_regate_below_floor_studio_and_none_beds_use_1000_floor(db):
    _persist(db, mk(pid=1, price=999, beds=0))     # studio, under the $1,000 floor
    _persist(db, mk(pid=2, price=999, beds=None))  # unknown beds, same floor
    assert sorted(persist.regate_below_floor(db)) == [1, 2]


def test_regate_below_floor_leaves_legit_listing_untouched(db):
    _persist(db, mk(pid=1, price=4000, beds=3))
    assert persist.regate_below_floor(db) == []
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=1"
    ).fetchone()[0] is None


def test_run_sweep_counts_floor_hidden(db):
    _persist(db, mk(pid=1, price=1395, beds=3))
    res = sweep.run_sweep(db, FakeBackend({}))
    assert res.floor_hidden == 1
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=1"
    ).fetchone()[0] == "below_price_floor"


# --- regate_below_floor SQL vs. scam.rules.price_floor parity ---------------
# regate.py hand-derives the same GREATEST shape in SQL rather than calling
# price_floor directly (no cross-language function call), so the two formulas
# could silently drift. Pin them equal, beds=None included (the `beds or 1` /
# COALESCE(beds, 1) null-floor).
@pytest.mark.parametrize("beds", [None, 0, 1, 2, 3, 50])
def test_regate_below_floor_sql_matches_price_floor(db, beds):
    sql_value = db.execute(
        "SELECT GREATEST(COALESCE(%(beds)s::smallint, 1), 1) * %(floor_per_bed)s",
        {"floor_per_bed": rules.GATE_PRICE_FLOOR_PER_BED, "beds": beds},
    ).fetchone()[0]
    assert sql_value == rules.price_floor(beds)


# --- regate_narrative: retro-hide already-accepted scam-narrative listings --
# (comp- and price-independent, DESIGN §5 gap fix -- catches a scam priced AT
# market that landed before this rule shipped, or was in-place-edited since.
# Only the REJECT tier is auto-hidden; the softer LLM-review tier and clean
# listings must stay visible.)

def test_regate_narrative_hides_reject_tier_live_listing(db):
    _persist(db, mk(pid=1, body="The keys will be sent via FedEx once payment "
                                "clears; no need to meet in person."))
    assert persist.regate_narrative(db) == [1]
    hidden_at, delisted_at = db.execute(
        "SELECT hidden_at, delisted_at FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert hidden_at is not None and delisted_at is None  # soft-hidden, not delisted
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=1"
    ).fetchone()[0] == "scam_narrative"
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("retro", "scam_narrative")


def test_regate_narrative_leaves_ambiguous_tell_and_clean_listing_visible(db):
    _persist(db, mk(pid=1, body="I am an honest and trustworthy landlord "
                                "looking for a responsible tenant."))
    _persist(db, mk(pid=2, body="Clean quiet unit, hardwood floors, laundry on site."))
    assert persist.regate_narrative(db) == []
    still_visible = db.execute(
        "SELECT cl_post_id FROM listings WHERE hidden_at IS NULL ORDER BY cl_post_id"
    ).fetchall()
    assert still_visible == [(1,), (2,)]


def test_run_sweep_counts_narrative_hidden(db):
    _persist(db, mk(pid=1, body="Please wire the deposit before you view the unit."))
    res = sweep.run_sweep(db, FakeBackend({}))
    assert res.narrative_hidden == 1
    assert db.execute(
        "SELECT hidden_reason FROM listings WHERE cl_post_id=1"
    ).fetchone()[0] == "scam_narrative"
