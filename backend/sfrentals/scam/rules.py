"""Stage-1 deterministic scam rules (DESIGN §5).

High-precision auto-REJECT signals only — false positives are unrecoverable
(§6), so anything short of a strong signal is deferred to the LLM as
'ambiguous'. Obvious-clean listings auto-PASS. The comps-based below-market
rule is implemented but gated off (settings.price_rule_enabled) until enough
data accrues to bootstrap medians.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import settings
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

# Auto-pass plausibility band for a real SF rent (USD/month).
PRICE_MIN, PRICE_MAX = 300, 30000
# Hard-reject band: values outside this are typo'd/miscategorized (for-sale
# posts, price typos) — junk, not rentals. Wider than the auto-pass band so
# genuinely high-end but real rents still route to the LLM, not auto-reject.
GATE_PRICE_MIN, GATE_PRICE_MAX = 100, 50000
# Below-market factor for the (disabled) comps rule.
BELOW_MARKET_FACTOR = 0.5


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
    # Implausible price → miscategorized/typo'd, never a real rental.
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
    # Comps-based below-market signal (disabled until data accrues).
    if (settings.price_rule_enabled and comp_median and listing.price
            and listing.price <= BELOW_MARKET_FACTOR * comp_median
            and (_has_offplatform(text) or not has_photos)):
        return RuleResult("reject", "below_market")

    # --- Auto-PASS: obvious clean ---
    price_ok = listing.price is not None and PRICE_MIN <= listing.price <= PRICE_MAX
    if has_photos and price_ok and not _has_offplatform(text):
        return RuleResult("pass", "clean")

    # --- Everything else is ambiguous → stage 2 ---
    return RuleResult("ambiguous")
