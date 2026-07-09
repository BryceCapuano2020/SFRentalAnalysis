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


# --- Per-bedroom hard price floor (reason_code below_price_floor) ---

@pytest.mark.parametrize("beds,floor", [(None, 1000), (0, 1000), (1, 1000),
                                          (2, 2000), (3, 3000)])
def test_price_floor_per_bed_formula(beds, floor):
    assert rules.price_floor(beds) == floor


@pytest.mark.parametrize("beds,price,rejected", [
    (3, 2999, True),   # 3BR under its $3,000 floor → scam bait
    (3, 3000, False),  # 3BR at the floor → clears it
    (2, 1100, True),   # real example: 2BR nowhere near $1,000/bed
])
def test_below_price_floor_boundary(beds, price, rejected):
    # Prices clear GATE_PRICE_MIN so this exercises the per-bed floor, not
    # implausible_price.
    r = rules.evaluate(mk(beds=beds, price=price, image_count=5))
    assert (r.decision == "reject" and r.reason_code == "below_price_floor") == rejected


# --- Per-bedroom luxury price ceiling (reason_code above_price_cap) ---

@pytest.mark.parametrize("beds,cap", [(0, 8000), (1, 8000), (2, 16000),
                                        (3, 22000), (4, 22000), (10, 22000)])
def test_luxury_price_cap_formula(beds, cap):
    assert rules.luxury_price_cap(beds) == cap


def test_luxury_price_cap_treats_null_beds_as_one_bedroom():
    assert rules.luxury_price_cap(None) == 8000


@pytest.mark.parametrize("beds,price,rejected", [
    (0, 8000, False),   # studio at cap → passes
    (0, 8001, True),    # studio over cap → rejected
    (1, 8000, False),
    (1, 8001, True),
    (2, 16000, False),  # 2BR at cap → passes
    (2, 16001, True),   # 2BR over cap → rejected
    (3, 22000, False),  # 3BR capped at the ceiling → passes
    (3, 22001, True),
    (4, 22000, False),  # 4BR still capped at the ceiling → passes
    (4, 22001, True),
])
def test_luxury_price_cap_boundary(beds, price, rejected):
    r = rules.evaluate(mk(beds=beds, price=price, image_count=5))
    assert (r.decision == "reject" and r.reason_code == "above_price_cap") == rejected


def test_luxury_price_cap_null_beds_uses_one_bedroom_floor():
    r = rules.evaluate(mk(beds=None, price=8001))
    assert r.decision == "reject" and r.reason_code == "above_price_cap"


def test_legit_midmarket_listing_clears_luxury_cap():
    # Ordinary 2BR well under the $16k cap must still auto-pass.
    assert rules.evaluate(mk(beds=2, price=4200)).decision == "pass"


# --- Room / SRO keyword rule (reason_code room_not_apartment) ---

@pytest.mark.parametrize("title,body", [
    ("Private SRO Room", "shared bathroom down the hall"),          # real title
    ("LARGE Spacious Single Room", "Single Room, quiet building"),  # real title
    ("Room for rent in the Mission", "furnished room, shared kitchen"),
    ("Cozy space", "private room available now, shared bath"),
    ("Great location", "rooms available in a Victorian"),
])
def test_room_offer_escalates_to_llm(title, body):
    # Priced like a real apartment ($1,800) but reads like a room offer. Real
    # SF in-law/ADU/legal-room stock exists, so this defers to the LLM rather
    # than auto-rejecting (a false reject is unrecoverable, §6).
    r = rules.evaluate(mk(title=title, body=body, price=1800))
    assert r.decision == "ambiguous" and r.reason_code == "room_not_apartment"


@pytest.mark.parametrize("title,body", [
    ("Spacious 2-Bedroom apartment", "large bedroom, in-unit laundry"),
    ("Great building for roommates", "bring your roommate, plenty of space"),
    ("Sunny 1BR", "big living room and dining room in a bright flat"),
])
def test_room_keyword_false_positives_pass(title, body):
    # Legit apartment copy that merely contains room/roommate must not trip.
    assert rules.evaluate(mk(title=title, body=body)).reason_code != "room_not_apartment"


@pytest.mark.parametrize("title,body", [
    # Real whole-apartment false positives from the prod dry-run: "shared
    # bath/kitchen" is a building amenity or in-unit copy, not a room offer.
    ("Spacious 3-2BR, Elev, Laundry", "shared laundry on site, shared kitchen amenity"),
    ("4 Bed/2 Bath Remodeled Townhouse", "two large bedrooms and a shared bath, plus a suite"),
])
def test_shared_space_whole_apartment_not_rejected(title, body):
    # A shared-X-only match must never auto-reject a whole unit (unrecoverable);
    # at most it defers to the LLM.
    assert rules.evaluate(mk(title=title, body=body, price=5400)).decision != "reject"


def test_shared_space_alone_is_ambiguous():
    # No strong room signal, just "shared bathroom" → demoted to the LLM.
    r = rules.evaluate(mk(title="Room in a Victorian", body="shared bathroom down the hall"))
    assert r.decision == "ambiguous" and r.reason_code == "shared_space_review"


# --- Beds/baths text-vs-field mismatch (ambiguous "beds_baths_text_mismatch") ---

def test_beds_baths_text_mismatch_fires_on_live_scam_body():
    # Live incident: body opens "2 bedroom, 2 bathroom apartment" but the
    # structured baths field is 1.0 -- a template reused across a
    # differently-configured unit.
    r = rules.evaluate(mk(
        body="Charming 2 bedroom, 2 bathroom apartment in a great location. "
             "Hardwood floors and in-unit laundry.",
        beds=2, baths=1.0))
    assert r.decision == "ambiguous" and r.reason_code == "beds_baths_text_mismatch"


def test_beds_baths_matching_text_does_not_fire():
    # Same opener, but baths now agrees with the structured field -- no signal.
    r = rules.evaluate(mk(
        body="Charming 2 bedroom, 2 bathroom apartment in a great location. "
             "Hardwood floors and in-unit laundry.",
        beds=2, baths=2.0))
    assert r.reason_code != "beds_baths_text_mismatch"


def test_beds_baths_mismatch_ignores_later_body_mentions():
    # "3rd bedroom" is flex-space prose well after the first sentence, not a
    # claim about the unit's actual bed count -- only the canonical opener
    # (first sentence) is scanned, so this must not fire.
    r = rules.evaluate(mk(
        body="Cozy 2 bedroom apartment near the park. The office could be a "
             "3rd bedroom for a home office or flex space.",
        beds=2))
    assert r.reason_code != "beds_baths_text_mismatch"


def test_beds_baths_mismatch_inert_without_structured_baths():
    # Body claims "2 bathroom" but the structured baths field is missing --
    # nothing to compare against, so no signal.
    r = rules.evaluate(mk(
        body="Charming 2 bedroom, 2 bathroom apartment in a great location. "
             "Hardwood floors and in-unit laundry.",
        beds=2, baths=None))
    assert r.reason_code != "beds_baths_text_mismatch"


def test_beds_baths_half_bath_text_matches_float_field():
    # ".5" convention: "1.5 bathroom" text must equal a baths=1.5 field.
    r = rules.evaluate(mk(
        body="Bright 2 bedroom, 1.5 bathroom home near downtown. Great light.",
        beds=2, baths=1.5))
    assert r.reason_code != "beds_baths_text_mismatch"


def test_beds_baths_half_bath_text_mismatch_fires():
    r = rules.evaluate(mk(
        body="Bright 2 bedroom, 1.5 bathroom home near downtown. Great light.",
        beds=2, baths=2.0))
    assert r.decision == "ambiguous" and r.reason_code == "beds_baths_text_mismatch"


# --- Attrs free-text scan surface + template-noise score (attrs_noise) ---

def test_attrs_noise_fires_on_live_scam_broker_and_fee_attrs():
    # Live incident evidence, verbatim: forged-broker near-miss ('Wuthorized'
    # ~ 'authorized') plus generator junk punctuation in the fee field -- both
    # invisible to a title+body-only scan.
    r = rules.evaluate(mk(attrs={
        "broker_name": "Wuthorized Broker Marchus R Sterling License 01.88.73.21",
        "application_fee_explained": "Refundable:: /||$28. application fee and |//$80. admin holding fee",
    }))
    assert r.decision == "ambiguous" and r.reason_code == "attrs_noise"


def test_attrs_noise_trust_vocab_near_miss_alone_fires():
    r = rules.evaluate(mk(attrs={"broker_name": "Wuthorized Broker Jane Doe"}))
    assert r.decision == "ambiguous" and r.reason_code == "attrs_noise"


def test_attrs_noise_junk_punctuation_alone_fires():
    r = rules.evaluate(mk(attrs={
        "application_fee_explained": "Refundable: /||$28 processing"}))
    assert r.decision == "ambiguous" and r.reason_code == "attrs_noise"


@pytest.mark.parametrize("attrs", [
    {"broker_name": "Authorized Broker Jane Doe"},        # exact spelling
    {"broker_name": "Licensed in CA #01234567"},           # exact spelling
    {"broker_fee_explained": "Great unit... call today!!!"},  # ellipsis/enthusiasm
])
def test_attrs_noise_false_positive_guards(attrs):
    assert rules.evaluate(mk(attrs=attrs)).reason_code != "attrs_noise"


def test_attrs_noise_ignores_unallowlisted_attrs_keys():
    # 'managed_by' is not a known free-text key (real PM boilerplate uses it) --
    # scanning it would flag legit multi-unit PM listings.
    r = rules.evaluate(mk(attrs={"managed_by": "Wuthorized Realty Group"}))
    assert r.reason_code != "attrs_noise"


def test_attrs_noise_does_not_flag_ordinary_typos():
    # Non-native-English small-landlord typos must never read as template noise.
    r = rules.evaluate(mk(
        title="Sunny apartement for rent - Excelsior",
        body="Hello, I am renting my apartement in Excelsior neighborhood. Is "
             "verry qwiet street and close to bus. Please call if intrested, thank you!",
    ))
    assert r.reason_code != "attrs_noise"


# --- free_text_excerpt (stage-2 prompt: attrs excerpt, redacted + truncated) ---

def test_free_text_excerpt_joins_allowlisted_keys_only():
    excerpt = rules.free_text_excerpt({
        "broker_name": "Wuthorized Broker Marchus R Sterling",
        "managed_by": "Not allowlisted",
    })
    assert "Wuthorized Broker" in excerpt
    assert "Not allowlisted" not in excerpt


def test_free_text_excerpt_redacts_contact_info():
    excerpt = rules.free_text_excerpt({
        "broker_fee_explained": "Call 415-555-1234 or landlord@example.com",
    })
    assert "415-555-1234" not in excerpt
    assert "landlord@example.com" not in excerpt
    assert "[redacted-phone]" in excerpt and "[redacted-email]" in excerpt


def test_free_text_excerpt_truncates():
    excerpt = rules.free_text_excerpt({"broker_name": "x" * 500}, max_len=300)
    assert len(excerpt) == 300


def test_free_text_excerpt_empty_when_no_allowlisted_keys():
    assert rules.free_text_excerpt({"managed_by": "some PM"}) == ""


# --- Evasive off-platform pivot (blocks auto-pass only, ambiguous "offplatform_evasive") ---

def test_evasive_offplatform_pivot_fires_on_live_scam_body():
    r = rules.evaluate(mk(body="Great apartment near everything. "
                                "Interested renters can message their phone number anytime."))
    assert r.decision == "ambiguous" and r.reason_code == "offplatform_evasive"


@pytest.mark.parametrize("body", [
    "Call me at 415-555-1212.",
    "Contact us at the office for a showing.",
    "Text or call 415-555-1212 anytime.",
])
def test_evasive_offplatform_false_positive_guards(body):
    r = rules.evaluate(mk(body=body))
    assert r.reason_code != "offplatform_evasive"


# --- Advance-fee keyword (ambiguous "advance_fee_review") ---

@pytest.mark.parametrize("body", [
    "A $200 holding fee is due to reserve the unit.",
    "There is a non-refundable reservation deposit of $150.",
    "A processing fee applies to all applications.",
])
def test_advance_fee_keyword_is_ambiguous(body):
    r = rules.evaluate(mk(body=body))
    assert r.decision == "ambiguous" and r.reason_code == "advance_fee_review"


def test_advance_fee_keyword_does_not_flag_normal_deposit_language():
    r = rules.evaluate(mk(body="First month, last month, and security deposit required."))
    assert r.reason_code != "advance_fee_review"


# --- Narrative/contact scam-tell scan (comp-independent, DESIGN §5) ---

@pytest.mark.parametrize("body", [
    "The keys will be sent via FedEx once payment clears; no need to meet in person.",
    "You can rent it sight unseen -- just send the deposit today to hold it.",
    "Please wire the deposit before you view the unit.",
    "I am currently deployed overseas and unable to meet in person, please wire "
    "the deposit to secure it.",
])
def test_narrative_scam_tell_reject_tier(body):
    r = rules.evaluate(mk(body=body))
    assert r.decision == "reject" and r.reason_code == "scam_narrative"


@pytest.mark.parametrize("body", [
    "I am an honest and trustworthy landlord looking for a responsible tenant.",
    "Owner relocated for a new opportunity, contact me directly for details.",
    "Please apply at www.rentalapp-external.com to be considered.",
])
def test_narrative_scam_tell_ambiguous_tier(body):
    r = rules.evaluate(mk(body=body))
    assert r.decision == "ambiguous" and r.reason_code == "scam_narrative_review"


def test_narrative_scam_tell_normal_listing_stays_clean():
    # mk()'s default clean body must not trip the narrative scan at all.
    assert rules.narrative_scam_signal(mk().body) is None
    assert rules.evaluate(mk()).decision == "pass"


def test_narrative_scam_tell_relocating_guardrail_not_rejected():
    # Bare "tenant relocating" -- no contact-only funnel, no courier/payment
    # co-occurrence -- must never hard-reject (a false reject is unrecoverable,
    # DESIGN §6), even though "relocating" alone is a legit, common phrase.
    body = ("This is a rent-controlled unit, tenant relocating for a new job "
            "opportunity. Available now, great natural light.")
    assert rules.narrative_scam_signal(body) is None
    assert rules.evaluate(mk(body=body)).decision != "reject"


# --- Comps-based below-market rule (bed-adjusted active comp median) ---

def hood(median: int) -> rules.Comp:
    return rules.Comp(median, is_citywide=False)


def citywide(median: int) -> rules.Comp:
    return rules.Comp(median, is_citywide=True)


@pytest.mark.parametrize("price,decision,code", [
    (1200, "reject", "below_market_scam"),       # 24% of 5000 → auto-reject
    (1250, "reject", "below_market_scam"),        # exactly 25% (<=) → auto-reject
    (1300, "ambiguous", "below_market_review"),   # 26% → LLM decides
    (1950, "ambiguous", "below_market_review"),   # 39% → LLM decides
    (2050, "pass", "clean"),                       # 41% → above band, clean
])
def test_below_market_hood_comps_thresholds(price, decision, code):
    # Hood-provenance comps keep both tiers (unchanged behavior).
    r = rules.evaluate(mk(price=price), comp=hood(5000))
    assert r.decision == decision and r.reason_code == code


def test_comps_rule_inert_without_median():
    # No hood / thin sample upstream → comp None → rule inert (auto-pass).
    assert rules.evaluate(mk(price=1200), comp=None).decision == "pass"


def test_studio_not_flagged_against_studio_comps():
    # Bed-adjusted comp (studio median ~$2.5k) → a $2,195 studio is normal, even
    # though an all-beds hood median would be far higher.
    r = rules.evaluate(mk(price=2195, beds=0, title="Remodeled Studio"), comp=hood(2500))
    assert r.decision != "reject"


# --- Citywide fallback comps: soft-floor reject band above the hard floor ---
# (DESIGN §5 gap fix) — the trimmed citywide median is now trustworthy enough
# to hard-reject the clear extreme (< 45%), while the middle band (45-65%)
# still only ever defers to the LLM. All prices below are bumped above the
# $2,000/bed hard floor (beds=2) so each test isolates the citywide check.

@pytest.mark.parametrize("price,decision,code", [
    (2600, "reject", "below_market_citywide_scam"),      # 43% of 6000 → auto-reject
    (2699, "reject", "below_market_citywide_scam"),      # 44.98% → auto-reject
    (2700, "ambiguous", "below_market_citywide"),          # exactly 45% (boundary, not <) → LLM
    (3800, "ambiguous", "below_market_citywide"),          # 63% → LLM decides
    (3899, "ambiguous", "below_market_citywide"),          # 64.98% → LLM decides
    (3900, "pass", "clean"),                                # exactly 65% → above band, clean
])
def test_below_market_citywide_comps_thresholds(price, decision, code):
    r = rules.evaluate(mk(price=price, beds=2), comp=citywide(6000))
    assert r.decision == decision and r.reason_code == code


def test_citywide_fallback_closes_soft_floor_gap_for_deep_discount():
    # Reconstructs CL 7944858624 ("Furnished 2BR Mission" at ~38% of the
    # citywide 2BR median) -- the motivating gap this feature closes. Before
    # this change a citywide-fallback comp only ever deferred this to a
    # price-conservative LLM; now a citywide median this far below is trusted
    # enough to auto-reject outright.
    r = rules.evaluate(
        mk(price=2500, beds=2, title="Furnished 2BR in the Mission"),
        comp=citywide(6600))
    assert r.decision == "reject" and r.reason_code == "below_market_citywide_scam"


def test_citywide_fallback_bayview_guardrail_not_rejected():
    # A legitimately cheap hood at 60-70% of the citywide median must survive:
    # never rejected, and above the wider 65% ambiguous factor, not even
    # ambiguous.
    r = rules.evaluate(mk(price=2700, beds=2), comp=citywide(4100))  # ~66%
    assert r.decision != "reject"
    assert r.reason_code != "below_market_citywide"


def test_citywide_fallback_very_deep_discount_now_auto_rejects():
    # ~24%-of-citywide price -- deep enough that even the wider citywide
    # median is trusted to auto-reject it (was ambiguous-only before this
    # feature).
    r = rules.evaluate(mk(price=2500, beds=2), comp=citywide(10500))
    assert r.decision == "reject" and r.reason_code == "below_market_citywide_scam"


# --- Price-per-sqft floor ---

def test_price_per_sqft_floor_fires_as_ambiguous():
    # $1,585 / 900 sqft ≈ $1.76/sqft < $2 floor → ambiguous, never reject.
    # Default (1BR) beds keeps this clear of the $1,000/bed hard floor, so it
    # isolates the price-per-sqft check.
    r = rules.evaluate(mk(price=1585, sqft=900))
    assert r.decision == "ambiguous" and r.reason_code == "implausible_price_per_sqft"


def test_price_per_sqft_floor_dodges_tiny_sqft_typo():
    # 900 sqft fat-fingered to 90 would read $17/sqft anyway, but the guard is
    # for the inverse: a real price on a sub-250 sqft value is not screened.
    r = rules.evaluate(mk(price=400, sqft=200, beds=0))  # $2/sqft but sqft < 250
    assert r.reason_code != "implausible_price_per_sqft"


def test_price_per_sqft_plausible_unit_untouched():
    # ~$3.1/sqft (2800/900) clears the $2 floor.
    assert rules.evaluate(mk(price=2800, sqft=900)).reason_code != "implausible_price_per_sqft"


# --- Farm-shape demotion predicate (persist.build_scam_context) ---

NONE_DUP = {"n_matches": 0, "n_distinct_hoods": 0, "price_spread": 0}
NONE_IMG = {"n_matches": 0, "n_distinct_hoods": 0}


def test_no_signals_is_not_farm_shaped():
    assert not rules.is_farm_shaped(NONE_DUP, NONE_IMG, NONE_DUP)


def test_body_dup_multi_hood_is_farm_shaped():
    body = {"n_matches": 2, "n_distinct_hoods": 2, "price_spread": 0}
    assert rules.is_farm_shaped(body, NONE_IMG, NONE_DUP)


def test_body_dup_same_hood_material_price_spread_is_farm_shaped():
    body = {"n_matches": 1, "n_distinct_hoods": 1,
           "price_spread": rules.FARM_PRICE_SPREAD + 1}
    assert rules.is_farm_shaped(body, NONE_IMG, NONE_DUP)


def test_body_dup_single_hood_same_price_is_legit_relist():
    body = {"n_matches": 3, "n_distinct_hoods": 1, "price_spread": 0}
    assert not rules.is_farm_shaped(body, NONE_IMG, NONE_DUP)


def test_image_dup_multi_hood_is_farm_shaped():
    img = {"n_matches": 2, "n_distinct_hoods": 2}
    assert rules.is_farm_shaped(NONE_DUP, img, NONE_DUP)


def test_image_dup_single_hood_is_legit_relist():
    img = {"n_matches": 2, "n_distinct_hoods": 1}
    assert not rules.is_farm_shaped(NONE_DUP, img, NONE_DUP)


def test_repost_group_multi_hood_is_farm_shaped():
    group = {"n_matches": 1, "n_distinct_hoods": 2, "price_spread": 0}
    assert rules.is_farm_shaped(NONE_DUP, NONE_IMG, group)


def test_repost_group_price_spread_is_farm_shaped():
    group = {"n_matches": 1, "n_distinct_hoods": 1,
            "price_spread": rules.FARM_PRICE_SPREAD + 1}
    assert rules.is_farm_shaped(NONE_DUP, NONE_IMG, group)


def test_repost_group_same_hood_same_price_is_legit_relist():
    group = {"n_matches": 1, "n_distinct_hoods": 1, "price_spread": 0}
    assert not rules.is_farm_shaped(NONE_DUP, NONE_IMG, group)
