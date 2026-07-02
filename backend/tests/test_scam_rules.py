import dataclasses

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


def test_below_market_but_plausible_price_is_ambiguous():
    # In the hard-reject band's plausible range but below auto-pass floor
    # (PRICE_MIN) → demoted from auto-pass to LLM, not rejected.
    assert rules.evaluate(mk(price=200)).decision == "ambiguous"


@pytest.mark.parametrize("price", [1_500_000, 840_000, 110_000, 80_000, 50_001, 99, 0])
def test_implausible_price_auto_rejects(price):
    r = rules.evaluate(mk(price=price))
    assert r.decision == "reject" and r.reason_code == "implausible_price"


@pytest.mark.parametrize("price", [100, 50_000])
def test_price_gate_boundaries_are_plausible(price):
    # Inclusive bounds: exactly at the edges is not an implausible-price reject.
    assert rules.evaluate(mk(price=price)).reason_code != "implausible_price"


def test_price_rule_disabled_by_default(monkeypatch):
    # Deeply below-market + no photos, but comps rule is off → still ambiguous
    # (not a rule reject) per DESIGN bootstrap.
    r = rules.evaluate(mk(price=800, image_count=0), comp_median=4000)
    assert r.decision == "ambiguous"


def test_price_rule_when_enabled_rejects(monkeypatch):
    # settings is a frozen dataclass → swap in a replaced copy.
    monkeypatch.setattr(rules, "settings",
                        dataclasses.replace(rules.settings, price_rule_enabled=True))
    r = rules.evaluate(mk(price=800, image_count=0), comp_median=4000)
    assert r.decision == "reject" and r.reason_code == "below_market"
