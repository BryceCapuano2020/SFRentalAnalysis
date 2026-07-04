"""Stage-1 deterministic scam/junk gate (DESIGN §5).

High-precision auto-REJECT signals only — false positives are unrecoverable
(§6), so anything short of a strong signal is deferred to the LLM as
'ambiguous'. Obvious-clean listings auto-PASS.

Three signals keep the dataset apartment-pure: a hard price floor (scam bait /
miscategorized posts, auto-reject), a room/SRO keyword rule (private rooms
mislabeled as apartments — deferred to the LLM, since real in-law/ADU/legal-room
stock exists), and a comps-based below-market rule (self-gating — inert until a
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
# Strong offer phrasing, but real SF in-law/ADU/legal-room stock exists, so this
# defers to the LLM rather than auto-rejecting. Word boundaries keep it off
# "bedroom", "living room", or a passing "roommate" in a normal listing.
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
# Bed-adjusted so a normal studio isn't judged against a hood median skewed by
# larger units. Deep discounts are scam bait; a false reject is unrecoverable
# (§6), so the milder tier defers to the LLM. Thresholds are per bed-bucket, so
# COMP_MIN_SAMPLE stays low to fire on day-one data.
COMP_MIN_SAMPLE = 4
# Citywide fallback needs a higher floor: it pools every neighborhood, so a
# handful of comps aren't representative — demand a fuller sample before trusting
# it (and even then it only ever defers, never rejects — see the factor below).
COMP_CITYWIDE_MIN_SAMPLE = 8
BELOW_MARKET_AMBIGUOUS_FACTOR = 0.40  # price < 40% of HOOD median → LLM decides
BELOW_MARKET_REJECT_FACTOR = 0.25     # price <= 25% of HOOD median → auto-reject
# Citywide-fallback comps get ONE tier and NEVER auto-reject: a legitimately
# cheap hood (Bayview) sits far under the citywide median with zero fraud, so a
# reject would mass-delete real listings. 50% is the split: the $1,585 Mission
# 2BR scam was ~38% of the ~$4.1k citywide 2BR median (caught → LLM), while
# rent-controlled / genuine deals at 60-70% of citywide stay untouched.
BELOW_MARKET_CITYWIDE_FACTOR = 0.50   # price < 50% of CITYWIDE median → ambiguous

# --- Price-per-sqft floor ---
# Comp-independent price sanity so a listing with no trustworthy comp is still
# screened. SF runs ~$4-6/sqft, so < $2/sqft is deep-outlier territory. Never
# auto-reject (sqft is self-reported and typo-prone); and require a real unit
# size so a micro-unit's fat-fingered sqft (e.g. "90") can't fabricate a ratio.
MIN_PRICE_PER_SQFT = 2.00
MIN_SQFT_FOR_PPSF = 250

# --- Farm-shape demotion (persist.build_scam_context) ---
# A rule-PASS demotes to ambiguous when its own dup/repost evidence is
# farm-shaped: same body/photos spread across neighborhoods, or recycled at a
# materially different price. A legit relist -- same body/photos, ONE hood,
# ONE price (a unit reposted over time, or PM boilerplate across same-priced
# units in a building) -- must stay pass (a false reject is unrecoverable, §6).
FARM_PRICE_SPREAD = 300  # $ spread among dup matches beyond which it's not a mere relist


@dataclass(frozen=True)
class Comp:
    """A comp median with its provenance. ``is_citywide`` marks a citywide
    beds-bucket fallback (used when the neighborhood bucket was too thin) — a
    much weaker per-listing signal, so the rules must never auto-reject on it."""
    median: int
    is_citywide: bool


@dataclass(frozen=True)
class RuleResult:
    decision: str  # 'reject' | 'pass' | 'ambiguous'
    reason_code: str = ""


def _has_offplatform(text: str) -> bool:
    return bool(_WIRE.search(text) or _OFFPLATFORM_FUNNEL.search(text)
                or _EMAIL.search(text) or _PHONE.search(text))


def evaluate(listing: ParsedListing, comp: Comp | None = None) -> RuleResult:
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
    # Room / SRO offer mislabeled as an apartment. Real SF in-law/ADU/legal-room
    # stock exists, so this is too noisy to auto-reject (a false reject is
    # unrecoverable, §6) — defer to the LLM, which can tell a genuine studio/
    # in-law unit from an actual shared-room offer. Checked before auto-PASS so
    # a plausibly-priced room with photos still gets LLM scrutiny.
    if _ROOM_OFFER.search(text):
        return RuleResult("ambiguous", "room_not_apartment")
    # Comps-based below-market signal. Provenance decides how hard we push: a
    # neighborhood x beds comp is trustworthy enough to auto-reject a deep
    # discount; a citywide fallback only ever defers to the LLM (see factors).
    # Runs BEFORE auto-PASS so a photos+plausible-price scam can't skip the LLM.
    if comp is not None and listing.price is not None:
        if comp.is_citywide:
            if listing.price < BELOW_MARKET_CITYWIDE_FACTOR * comp.median:
                return RuleResult("ambiguous", "below_market_citywide")
        else:
            if listing.price <= BELOW_MARKET_REJECT_FACTOR * comp.median:
                return RuleResult("reject", "below_market_scam")
            if listing.price < BELOW_MARKET_AMBIGUOUS_FACTOR * comp.median:
                return RuleResult("ambiguous", "below_market_review")

    # Price-per-sqft floor: an implausibly low $/sqft defers to the LLM. Never
    # auto-reject — sqft is self-reported. Guard on MIN_SQFT_FOR_PPSF to dodge
    # micro-unit sqft typos. Also runs before auto-PASS.
    if (listing.price is not None and listing.sqft is not None
            and listing.sqft >= MIN_SQFT_FOR_PPSF
            and listing.price / listing.sqft < MIN_PRICE_PER_SQFT):
        return RuleResult("ambiguous", "implausible_price_per_sqft")

    # Weak room signal: too noisy to auto-reject, too suspect to auto-pass.
    if _SHARED_SPACE.search(text):
        return RuleResult("ambiguous", "shared_space_review")

    # --- Auto-PASS: obvious clean ---
    price_ok = listing.price is not None and PRICE_MIN <= listing.price <= PRICE_MAX
    if has_photos and price_ok and not _has_offplatform(text):
        return RuleResult("pass", "clean")

    # --- Everything else is ambiguous → stage 2 ---
    return RuleResult("ambiguous")


def is_farm_shaped(body_dup: dict, image_dup: dict, repost_group: dict) -> bool:
    """Pure predicate over dup-signal dicts (persist.scam_corpus's
    body_dup_signal/image_dup_signal/repost_group_signal shapes): True when the
    duplication looks like a template farm rather than a legit relist. Any of:
      - body-dup matches spanning >=2 neighborhoods, or a >FARM_PRICE_SPREAD ask;
      - image-dup matches spanning >=2 neighborhoods;
      - a repost group with other members spanning >=2 neighborhoods, or a
        >FARM_PRICE_SPREAD ask.
    A same-hood, same-price match (a relisted unit, or PM boilerplate across
    same-priced units in one building) never trips this."""
    if body_dup.get("n_matches") and (
            body_dup.get("n_distinct_hoods", 0) >= 2
            or body_dup.get("price_spread", 0) > FARM_PRICE_SPREAD):
        return True
    if image_dup.get("n_matches") and image_dup.get("n_distinct_hoods", 0) >= 2:
        return True
    if repost_group.get("n_matches") and (
            repost_group.get("n_distinct_hoods", 0) >= 2
            or repost_group.get("price_spread", 0) > FARM_PRICE_SPREAD):
        return True
    return False
