"""Stage-1 deterministic scam/junk gate (DESIGN §5).

High-precision auto-REJECT signals only — false positives are unrecoverable
(§6), so anything short of a strong signal is deferred to the LLM as
'ambiguous'. Obvious-clean listings auto-PASS.

Three gates keep the dataset apartment-pure: a hard price floor (scam bait /
miscategorized posts), a room/SRO keyword rule (private rooms mislabeled as
apartments), and a comps-based below-market rule (self-gating — inert until a
neighborhood has a trustworthy comp sample).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import ParsedListing

# --- High-precision scam language (wire/off-platform, absent-landlord) ---
_WIRE = re.compile(
    r"\b(wire\s+transfer|western\s+union|money\s?gram|zelle|cash\s*app|"
    r"cashier'?s?\s+check|money\s+order|bitcoin|gift\s+card|venmo\s+(?:the\s+)?deposit)\b",
    re.I,
)
_ABSENT_LANDLORD = re.compile(
    r"\b(out\s+of\s+(?:the\s+)?(?:town|state|country)|"
    r"currently\s+(?:abroad|overseas)|god[-\s]?fearing|"
    r"missionary|relocat(?:ed|ing)\s+(?:for|to)\s+work|"
    r"keys?\s+(?:will\s+be\s+)?(?:mailed|shipped|sent\s+(?:to\s+you\s+)?(?:via|by)\s+mail))\b",
    re.I,
)
_OFFPLATFORM_FUNNEL = re.compile(
    r"\b(text\s+me\s+(?:at|on)\s|contact\s+me\s+(?:at|directly)|"
    r"email\s+me\s+(?:at|directly))\b",
    re.I,
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"\b\d{3}[\s.\-]\d{3}[\s.\-]\d{4}\b")

# --- Room / SRO offers miscategorized as apartments ---
# Strong, high-precision offer phrasing only — auto-reject. Word boundaries keep
# it off "bedroom", "living room", or a passing "roommate" in a normal listing.
_ROOM_OFFER = re.compile(
    r"\bSRO\b"
    r"|\b(?:private|single|furnished)\s+room\b"
    r"|\brooms?\s+(?:for\s+rent|available|to\s+rent)\b",
    re.I,
)
# Weak signal: "shared bath/kitchen" reads as a building amenity or in-unit copy
# in whole apartments ("shared laundry", "two bedrooms and a shared bath") as
# often as it flags a room, so it must NOT auto-reject (a false reject is
# unrecoverable, §6) — demote to ambiguous and let the LLM decide.
_SHARED_SPACE = re.compile(r"\bshared\s+(?:bath(?:room)?|kitchen)\b", re.I)

# Hard price floor/ceiling (USD/month). Below the floor a "rental" is scam bait
# or a miscategorized room/SRO — junk, not an apartment. The wide ceiling still
# routes genuine high-end rents to the LLM rather than auto-rejecting them.
GATE_PRICE_MIN, GATE_PRICE_MAX = 1000, 50000
# Auto-pass plausibility band: within it, with photos and no scam signals, a
# listing is obviously clean. Narrower on top so high-end rents defer to the LLM.
PRICE_MIN, PRICE_MAX = GATE_PRICE_MIN, 30000

# --- Comps-based below-market rule (DESIGN §5) ---
# Self-gating: inert unless the listing's neighborhood x bedroom bucket has
# >= COMP_MIN_SAMPLE active comps (thin/absent bucket → comp_median is None
# upstream). Comps are bed-adjusted so a normal studio isn't judged against a
# hood median skewed by larger units. Deep discounts are scam bait; a false
# reject is unrecoverable (§6), so the milder tier defers to the LLM. The
# threshold is per bed-bucket, so it stays low to fire on day-one data.
COMP_MIN_SAMPLE = 4
BELOW_MARKET_AMBIGUOUS_FACTOR = 0.40  # price < 40% of comp median → LLM decides
BELOW_MARKET_REJECT_FACTOR = 0.25     # price <= 25% of comp median → auto-reject


@dataclass(frozen=True)
class RuleResult:
    decision: str  # 'reject' | 'pass' | 'ambiguous'
    reason_code: str = ""


def _has_offplatform(text: str) -> bool:
    return bool(_WIRE.search(text) or _OFFPLATFORM_FUNNEL.search(text)
                or _EMAIL.search(text) or _PHONE.search(text))


def evaluate(listing: ParsedListing, comp_median: int | None = None) -> RuleResult:
    """Classify via deterministic rules → reject / pass / ambiguous."""
    text = f"{listing.title or ''}\n{listing.body or ''}"
    has_photos = listing.image_count > 0

    # --- Auto-REJECT: high-precision signals ---
    # Hard price floor/ceiling → scam bait or miscategorized, never an apartment.
    if listing.price is not None and not (
            GATE_PRICE_MIN <= listing.price <= GATE_PRICE_MAX):
        return RuleResult("reject", "implausible_price")
    if _WIRE.search(text):
        return RuleResult("reject", "wire_transfer")
    if _ABSENT_LANDLORD.search(text):
        return RuleResult("reject", "absent_landlord")
    # Off-platform contact funnel with zero photos.
    if not has_photos and (_OFFPLATFORM_FUNNEL.search(text)
                           or _EMAIL.search(text) or _PHONE.search(text)):
        return RuleResult("reject", "offplatform_no_photos")
    # Room / SRO offer mislabeled as an apartment (checked before auto-PASS so a
    # plausibly-priced room with photos is still rejected).
    if _ROOM_OFFER.search(text):
        return RuleResult("reject", "room_not_apartment")
    # Comps-based below-market signal. Inert without a trustworthy comp median.
    if comp_median and listing.price is not None:
        if listing.price <= BELOW_MARKET_REJECT_FACTOR * comp_median:
            return RuleResult("reject", "below_market_scam")
        if listing.price < BELOW_MARKET_AMBIGUOUS_FACTOR * comp_median:
            return RuleResult("ambiguous", "below_market_review")

    # Weak room signal: too noisy to auto-reject, too suspect to auto-pass.
    if _SHARED_SPACE.search(text):
        return RuleResult("ambiguous", "shared_space_review")

    # --- Auto-PASS: obvious clean ---
    price_ok = listing.price is not None and PRICE_MIN <= listing.price <= PRICE_MAX
    if has_photos and price_ok and not _has_offplatform(text):
        return RuleResult("pass", "clean")

    # --- Everything else is ambiguous → stage 2 ---
    return RuleResult("ambiguous")
