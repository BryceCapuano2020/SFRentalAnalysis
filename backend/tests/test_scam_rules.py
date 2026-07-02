import pytest

from sfrentals.models import ParsedListing
from sfrentals.scam import rules


def mk(**kw) -> ParsedListing:
    base = dict(cl_post_id=1, subarea="sfc", url="u", title="Nice 1BR in the Mission",
                body="Clean quiet unit, hardwood floors, laundry on site.",
                price=2800, beds=1, image_count=5)
    base.update(kw)
    return ParsedListing(**base)


def test_clean_listing_auto_passes():
    assert rules.evaluate(mk()).decision == "pass"


@pytest.mark.parametrize("phrase,code", [
    ("Please pay the deposit via Western Union before viewing.", "wire_transfer"),
    ("Send rent through Zelle to hold the unit.", "wire_transfer"),
    ("Pay with a cashier's check to reserve.", "wire_transfer"),
])
def test_wire_transfer_auto_rejects(phrase, code):
    r = rules.evaluate(mk(body=phrase))
    assert r.decision == "reject" and r.reason_code == code


def test_absent_landlord_auto_rejects():
    r = rules.evaluate(mk(body="I am currently out of the country, keys will be mailed to you."))
    assert r.decision == "reject" and r.reason_code == "absent_landlord"


def test_offplatform_contact_with_no_photos_rejects():
    r = rules.evaluate(mk(body="Email me at owner@example.com for details.", image_count=0))
    assert r.decision == "reject" and r.reason_code == "offplatform_no_photos"


def test_offplatform_contact_with_photos_is_ambiguous():
    # Contact info but photos present → not high-precision → defer to LLM.
    r = rules.evaluate(mk(body="Text me at 415-555-1212.", image_count=4))
    assert r.decision == "ambiguous"


def test_no_photos_clean_text_is_ambiguous():
    assert rules.evaluate(mk(image_count=0)).decision == "ambiguous"


def test_missing_price_is_ambiguous():
    assert rules.evaluate(mk(price=None)).decision == "ambiguous"


@pytest.mark.parametrize("price", [1_500_000, 840_000, 110_000, 80_000, 50_001,
                                   999, 800, 500, 175, 99, 0])
def test_implausible_price_auto_rejects(price):
    r = rules.evaluate(mk(price=price))
    assert r.decision == "reject" and r.reason_code == "implausible_price"


@pytest.mark.parametrize("price,rejected", [(999, True), (1000, False)])
def test_price_floor_boundary(price, rejected):
    # $1,000 hard floor: 999 is junk/scam bait; 1000 clears the floor.
    r = rules.evaluate(mk(price=price))
    assert (r.reason_code == "implausible_price") == rejected


@pytest.mark.parametrize("price", [1000, 50_000])
def test_price_gate_boundaries_are_plausible(price):
    # Inclusive bounds: exactly at the edges is not an implausible-price reject.
    assert rules.evaluate(mk(price=price)).reason_code != "implausible_price"


# --- Room / SRO keyword rule (reason_code room_not_apartment) ---

@pytest.mark.parametrize("title,body", [
    ("Private SRO Room", "shared bathroom down the hall"),          # real title
    ("LARGE Spacious Single Room", "Single Room, quiet building"),  # real title
    ("Room for rent in the Mission", "furnished room, shared kitchen"),
    ("Cozy space", "private room available now, shared bath"),
    ("Great location", "rooms available in a Victorian"),
])
def test_room_offer_auto_rejects(title, body):
    # Priced like a real apartment ($1,800) but still a room → rejected.
    r = rules.evaluate(mk(title=title, body=body, price=1800))
    assert r.decision == "reject" and r.reason_code == "room_not_apartment"


@pytest.mark.parametrize("title,body", [
    ("Spacious 2-Bedroom apartment", "large bedroom, in-unit laundry"),
    ("Great building for roommates", "bring your roommate, plenty of space"),
    ("Sunny 1BR", "big living room and dining room in a bright flat"),
])
def test_room_keyword_false_positives_pass(title, body):
    # Legit apartment copy that merely contains room/roommate must not trip.
    assert rules.evaluate(mk(title=title, body=body)).reason_code != "room_not_apartment"


# --- Comps-based below-market rule (comp_median from mv_neighborhood_stats) ---

@pytest.mark.parametrize("price,decision,code", [
    (1200, "reject", "below_market_scam"),       # 24% of 5000 → auto-reject
    (1250, "reject", "below_market_scam"),        # exactly 25% (<=) → auto-reject
    (1300, "ambiguous", "below_market_review"),   # 26% → LLM decides
    (1950, "ambiguous", "below_market_review"),   # 39% → LLM decides
    (2050, "pass", "clean"),                       # 41% → above band, clean
])
def test_below_market_comps_thresholds(price, decision, code):
    r = rules.evaluate(mk(price=price), comp_median=5000)
    assert r.decision == decision and r.reason_code == code


def test_comps_rule_inert_without_median():
    # No hood / thin sample upstream → comp_median None → rule inert (auto-pass).
    assert rules.evaluate(mk(price=1200), comp_median=None).decision == "pass"
