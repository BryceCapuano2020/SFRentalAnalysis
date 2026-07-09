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

import difflib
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

# --- Attrs free-text scan surface ---
# title+body misses evidence CL puts in structured attrs (broker/fee fields are
# free text the poster types in). Keys below come in two forms because
# _parse_attrs stores both the class-encoded key and the label-derived one for
# the same value (see detail.py::_parse_attrs) -- allowlisted, not "any attrs
# value", so enum-ish fields (rent_period, laundry, ...) never enter the scan.
_FREETEXT_ATTR_KEYS = frozenset({
    "broker_name", "listed by",
    "broker_fee_explained", "broker fee details",
    "application_fee_explained", "application fee details",
})


def attrs_text(attrs: dict) -> str:
    """Public: same title+body+attrs wide-text assembly evaluate() uses,
    exposed for call sites outside this module (persist.regate.regate_narrative)
    that need to re-run a text-only rule against stored listing columns
    without reconstructing a full ParsedListing."""
    return "\n".join(v for k, v in attrs.items()
                      if k in _FREETEXT_ATTR_KEYS and isinstance(v, str))


def redact_contact(text: str) -> str:
    """Strip emails/phones before text reaches a third-party LLM. Shared by the
    body/title redaction in llm.py and the attrs excerpt below -- one place
    owns "what counts as contact info" for everything sent off-box."""
    return _PHONE.sub("[redacted-phone]", _EMAIL.sub("[redacted-email]", text))


# Stage-2 prompt cap for the attrs excerpt: enough to carry a broker/fee field's
# forged tell without ballooning the per-listing token cost.
ATTRS_EXCERPT_MAX_LEN = 300


def free_text_excerpt(attrs: dict, max_len: int = ATTRS_EXCERPT_MAX_LEN) -> str:
    """Contact-redacted, truncated excerpt of the free-text attrs (broker/fee
    fields) for the stage-2 LLM prompt -- the same allowlisted keys the wide-text
    scan above reads, since those fields carry the forged-authority/fee tells a
    title+body-only prompt never saw."""
    return redact_contact(attrs_text(attrs))[:max_len]


# --- Template-noise score (ambiguous "attrs_noise") ---
# NOT a spell-checker: real landlords write badly (typos, non-native English)
# and must never be flagged for it (equity risk) -- these two detectors are
# narrow enough to miss ordinary bad grammar and catch only forged-template
# noise: a trust word botched by a name/license generator, and the junk
# punctuation such generators leave in fee fields.
_TRUST_VOCAB = (
    "authorized", "licensed", "license", "broker", "realtor",
    "verified", "guaranteed", "insured", "bonded", "certified",
)
_TRUST_WORD_MIN_LEN = 4  # dodge spurious near-matches on short common words
_WORD_RE = re.compile(r"[A-Za-z]+")
_JUNK_PUNCT = re.compile(r"[|/]{2,}|:{2,}")  # /||, |//, :: -- excludes ".../!!!"


def _trust_vocab_near_miss(text: str) -> bool:
    for word in _WORD_RE.findall(text.lower()):
        if len(word) < _TRUST_WORD_MIN_LEN or word in _TRUST_VOCAB:
            continue
        if difflib.get_close_matches(word, _TRUST_VOCAB, n=1, cutoff=0.8):
            return True
    return False


def _attrs_noise(text: str) -> bool:
    return _trust_vocab_near_miss(text) or bool(_JUNK_PUNCT.search(text))


# --- Evasive off-platform pivot (blocks auto-pass only) ---
# "message their phone number" etc: a contact verb pointed at a third-person/
# self-referential channel instead of an actual number -- dodges _EMAIL/_PHONE
# entirely. Never feeds a reject path; only downgrades what would have been an
# auto-pass, since a real "call/text 415-555-1212" or "contact us" must not trip it.
_OFFPLATFORM_EVASIVE = re.compile(
    r"\b(?:message|text|call|contact|reach)\w*\s+(?:their|his|her|my|"
    r"the\s+(?:owner|landlord)'?s?)\s+(?:phone\s+)?(?:number|contact|cell|line)\b",
    re.I,
)

# --- Advance-fee keyword (ambiguous "advance_fee_review") ---
_ADVANCE_FEE = re.compile(r"\b(holding|reservation|processing)\s+(fee|deposit)\b", re.I)

# --- Narrative/contact scam-tell scan (comp-independent, DESIGN §5) ---
# Classic rental-scam NARRATIVES are high-precision and price-independent --
# they catch a scam priced AT market, which every price-based rule above
# structurally cannot. _ABSENT_LANDLORD already hard-rejects the strongest
# absentee case (out of town/state/country, currently abroad/overseas,
# god-fearing, missionary, relocated FOR WORK, keys mailed/shipped/sent via
# mail); the patterns below are the softer/adjacent tells it misses, not a
# duplicate of it.
#
# REJECT tier: near-certain scam-shaped phrasings. Tuned tight -- narrative
# alone (e.g. bare "relocating") never rejects; the reject patterns require
# either a courier-specific claim _ABSENT_LANDLORD's mail-only wording misses,
# or narrative CO-OCCURRING with a payment/remote-access verb within the same
# sentence ([^.]{0,N} bounds the window so it can't bridge two unrelated
# sentences).
_NARRATIVE_KEYS_COURIER = re.compile(
    r"\bkeys?\s+(?:will\s+be\s+|can\s+be\s+|are\s+being\s+)?"
    r"(?:mailed|shipped|sent|couriered)\s+(?:to\s+you\s+)?"
    r"(?:via|by|through)\s+(?:fedex|ups|usps|dhl|courier)\b",
    re.I,
)
_NARRATIVE_SIGHT_UNSEEN = (
    r"(?:rent(?:ed|ing)?\s+(?:it\s+|the\s+(?:unit|apartment|place)\s+)?sight[- ]unseen|"
    r"without\s+(?:ever\s+)?(?:seeing|viewing|touring)\s+(?:it|the\s+(?:unit|apartment|place|room))|"
    r"no\s+need\s+to\s+(?:view|see|tour)\s+(?:it|the\s+(?:unit|apartment|place)))"
)
_NARRATIVE_PAYMENT = (
    r"(?:deposit|first\s+month'?s?\s+rent|send\s+(?:the\s+)?(?:payment|money|funds)|"
    r"wire\s+(?:the\s+)?(?:deposit|money|funds)|"
    r"pay(?:ment)?\s+(?:in\s+advance|before\s+(?:you\s+)?(?:see|view|tour))|"
    r"hold\s+(?:the\s+)?(?:unit|apartment)\s+with\s+(?:a\s+)?(?:deposit|payment))"
)
_NARRATIVE_SIGHT_UNSEEN_PAY = re.compile(
    rf"(?:{_NARRATIVE_SIGHT_UNSEEN}[^.]{{0,120}}{_NARRATIVE_PAYMENT}|"
    rf"{_NARRATIVE_PAYMENT}[^.]{{0,120}}{_NARRATIVE_SIGHT_UNSEEN})",
    re.I,
)
_NARRATIVE_DEPOSIT_BEFORE_VIEWING = re.compile(
    r"\b(?:wire|send|pay|venmo|zelle)\s+(?:the\s+|your\s+)?"
    r"(?:deposit|first\s+month'?s?\s+rent)\s+before\s+(?:you\s+)?"
    r"(?:see|view|touring|tour|viewing|visiting|the\s+viewing)\b",
    re.I,
)
_NARRATIVE_DEPLOYED = re.compile(
    r"\b(?:deployed|on\s+deployment|active[-\s]duty|stationed\s+overseas)\b[^.]{0,100}\b"
    r"(?:can'?t\s+meet|unable\s+to\s+meet|meet\s+in\s+person|"
    r"wire\s+(?:the\s+)?(?:deposit|money|rent)|send\s+(?:the\s+)?(?:deposit|money|rent)|"
    r"pay\s+(?:the\s+)?(?:deposit|rent)\s+remotely)\b",
    re.I,
)
_NARRATIVE_REJECT_PATTERNS = (
    _NARRATIVE_KEYS_COURIER, _NARRATIVE_SIGHT_UNSEEN_PAY,
    _NARRATIVE_DEPOSIT_BEFORE_VIEWING, _NARRATIVE_DEPLOYED,
)

# AMBIGUOUS tier: softer single tells, common enough in legit copy (a PM's
# "trustworthy tenants wanted" screening line, a genuinely relocating owner,
# a normal application link) that a false reject would be unrecoverable
# (§6) -- defer to the LLM rather than auto-reject.
_NARRATIVE_TRUST_SELLING_POINT = re.compile(
    r"\bi\s*'?\s*am\s+(?:an?\s+)?(?:honest|trustworthy|god[-\s]?fearing|god[-\s]?loving)\b|"
    r"\b(?:honest|trustworthy)\s+(?:landlord|owner|tenants?)\b|"
    r"\bgod[-\s]?fearing\b|\bgod[-\s]?loving\b",
    re.I,
)
# Bare "relocating" must NOT flag on its own (a legit "rent-controlled, tenant
# relocating" listing is common) -- only relocation narrative CO-OCCURRING
# with a contact-only funnel line reads as the scam-shaped "I'm gone, just
# contact me" pitch.
_NARRATIVE_RELOCATED_CONTACT_ONLY = re.compile(
    r"\brelocat(?:ed|ing)\b[^.]{0,120}\b(?:contact\s+me|text\s+me|email\s+me|reach\s+(?:out\s+to\s+)?me)\b|"
    r"\b(?:contact\s+me|text\s+me|email\s+me)\b[^.]{0,120}\brelocat(?:ed|ing)\b",
    re.I,
)
_NARRATIVE_APPLICATION_REDIRECT = re.compile(
    r"\bapply\w*\b[^.]{0,60}\b(?:https?://\S+|www\.\S+|\S+\.(?:com|net|org|co)\b|"
    r"external\s+(?:site|form|link)|third[-\s]?party\s+(?:site|form))",
    re.I,
)
_NARRATIVE_AMBIGUOUS_PATTERNS = (
    _NARRATIVE_TRUST_SELLING_POINT, _NARRATIVE_RELOCATED_CONTACT_ONLY,
    _NARRATIVE_APPLICATION_REDIRECT,
)

NARRATIVE_SCAM_REASON = "scam_narrative"
NARRATIVE_SCAM_REVIEW_REASON = "scam_narrative_review"


def narrative_scam_signal(text: str) -> tuple[str, str] | None:
    """Classify comp-independent scam NARRATIVE/contact tells over ``text``
    (title+body, or wide_text with attrs folded in -- caller's choice). Two
    tiers, reject checked first: near-certain scam-shaped phrasings return
    ('reject', NARRATIVE_SCAM_REASON); softer single tells return
    ('ambiguous', NARRATIVE_SCAM_REVIEW_REASON). Returns None when neither
    matches. Pure text predicate -- no price/photos/comp dependency, so it
    catches a scam priced AT market that every price-based rule structurally
    cannot, and it's reusable as-is by both evaluate() (ingest) and
    persist.regate.regate_narrative (retro sweep)."""
    if any(p.search(text) for p in _NARRATIVE_REJECT_PATTERNS):
        return ("reject", NARRATIVE_SCAM_REASON)
    if any(p.search(text) for p in _NARRATIVE_AMBIGUOUS_PATTERNS):
        return ("ambiguous", NARRATIVE_SCAM_REVIEW_REASON)
    return None

# --- Beds/baths text-vs-field mismatch (ambiguous "beds_baths_text_mismatch") ---
# A template body reused across differently-configured units: the canonical scam
# opener ("N bedroom, M bathroom apartment...") states a count that contradicts
# the structured field. Scanning ONLY the first sentence is deliberate -- later
# prose routinely floats a number that isn't a claim about the unit ("office
# could be a 3rd bedroom" flex-space pitch), and scanning the whole body would
# misfire on that. No mention in the first sentence, or no structured field to
# check against, means no signal.
_FIRST_SENT_BEDS = re.compile(r"\b(\d+)\s*bed(?:room)?s?\b", re.I)
_FIRST_SENT_BATHS = re.compile(r"\b(\d+(?:\.\d)?)\s*bath(?:room)?s?\b", re.I)
# Sentence end = a period followed by whitespace/end-of-string, NOT a bare "."
# -- a plain split(".") would cut "1.5 bathroom" in half at the decimal point.
_SENTENCE_END = re.compile(r"\.(?=\s|$)")


def _first_sentence(body: str) -> str:
    m = _SENTENCE_END.search(body)
    return body[:m.start()] if m else body


def _beds_baths_text_mismatch(listing: ParsedListing) -> bool:
    first_sentence = _first_sentence(listing.body or "")
    if listing.beds is not None:
        m = _FIRST_SENT_BEDS.search(first_sentence)
        if m and int(m.group(1)) != listing.beds:
            return True
    if listing.baths is not None:
        m = _FIRST_SENT_BATHS.search(first_sentence)
        if m and float(m.group(1)) != listing.baths:
            return True
    return False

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

# --- Per-bedroom luxury price ceiling ---
# Ultra-luxury rentals are real, not scams, but they skew the analytics visuals
# and are out of scope for an apartment-market analysis -- auto-reject rather
# than defer to the LLM. Stricter than GATE_PRICE_MAX for anything under 3BR.
LUXURY_CAP_PER_BED = 8000
LUXURY_CAP_MAX = 22000
# Shared reason code: the ingest-time rule below, the sweep-time retro-hide
# (regate.regate_over_cap), and the touch_seen in-place-edit guard all cite
# this same literal so gate_accuracy/log greps never have to reconcile
# near-duplicate strings.
ABOVE_PRICE_CAP_REASON = "above_price_cap"


def luxury_price_cap(beds: int | None) -> int:
    """cap(beds) = min(LUXURY_CAP_MAX, GREATEST(beds, 1) * LUXURY_CAP_PER_BED).
    ``beds or 1`` floors both None (unknown) and 0 (studio) at 1 bedroom's worth
    of cap -- without the floor a studio's beds=0 would zero out the cap and
    reject every studio outright."""
    return min(LUXURY_CAP_MAX, max(beds or 1, 1) * LUXURY_CAP_PER_BED)


# --- Per-bedroom hard price floor ---
# Absolute, comp-independent scam-bait floor: a real multi-bedroom SF unit is
# never a few hundred dollars per bedroom. Mirror of luxury_price_cap (the
# per-bed ceiling) — the deterministic backstop the comp-relative below-market
# rule lacks when a thin/poisoned comp bucket disarms it (and every other price
# signal only ever defers to a price-conservative LLM). Auto-reject.
GATE_PRICE_FLOOR_PER_BED = 1000
BELOW_PRICE_FLOOR_REASON = "below_price_floor"


def price_floor(beds: int | None) -> int:
    """floor(beds) = GREATEST(beds, 1) * GATE_PRICE_FLOOR_PER_BED. `beds or 1`
    floors both None (unknown) and 0 (studio) at one bedroom's worth, mirroring
    luxury_price_cap — a studio/1BR keeps the existing GATE_PRICE_MIN floor,
    while 2BR+ get the stricter per-bed floor."""
    return max(beds or 1, 1) * GATE_PRICE_FLOOR_PER_BED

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
# Shared reason code with regate.regate_below_market (the sweep-time re-run of
# this same rule): keeping the literal identical, unprefixed, lets the ingest-
# time reject flow through the same hide_listings/exoneration/gate_accuracy
# path as its sweep twin, rather than the 'quarantine:'-prefixed dead end other
# rule-stage rejects get (persist.quarantine_listings) — a false-positive below-
# market reject must be as recoverable as one caught a cycle later.
BELOW_MARKET_SCAM_REASON = "below_market_scam"
# Citywide-fallback comps now get TWO tiers, same shape as the hood tier but
# wider (a citywide median is a weaker per-listing signal, so both bands sit
# further out): the trimmed citywide median is trustworthy enough to
# hard-reject the CLEAR extreme (the $1k/bed hard floor sits at only ~35% of a
# real SF 1BR, and scams cluster in the gap between it and market), while the
# middle band still only ever defers to a price-conservative LLM. A
# legitimately cheap hood (Bayview) sitting at 60-70% of the citywide median
# must stay untouched -- that's why AMBIGUOUS is 0.65, not tighter. The
# $1,585 Mission 2BR scam was ~38% of the ~$4.1k citywide 2BR median: below
# REJECT (0.45), so it's now auto-rejected instead of merely deferred.
BELOW_MARKET_CITYWIDE_REJECT_FACTOR = 0.45  # price < 45% of CITYWIDE median → auto-reject
BELOW_MARKET_CITYWIDE_SCAM_REASON = "below_market_citywide_scam"
BELOW_MARKET_CITYWIDE_FACTOR = 0.65   # price < 65% of CITYWIDE median → ambiguous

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
    weaker per-listing signal than a hood comp, so its reject/ambiguous bands
    sit further out (BELOW_MARKET_CITYWIDE_REJECT_FACTOR/_FACTOR vs the hood
    tier's tighter factors) rather than never rejecting at all."""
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
    # Widened scan surface: title+body+allowlisted free-text attrs (broker/fee
    # fields CL stores structurally, invisible to a title+body-only regex).
    wide_text = f"{text}\n{attrs_text(listing.attrs)}"
    has_photos = listing.image_count > 0

    # --- Auto-REJECT: high-precision signals ---
    # Hard price floor/ceiling → scam bait or miscategorized, never an apartment.
    if listing.price is not None and not (
            GATE_PRICE_MIN <= listing.price <= GATE_PRICE_MAX):
        return RuleResult("reject", "implausible_price")
    # Per-bedroom hard floor: below it a multi-bed unit is scam bait — the
    # deterministic absolute-price backstop the comp-relative below-market rule
    # lacks. Reason distinct from implausible_price (a per-bed judgment, not the
    # flat plausibility band).
    if listing.price is not None and listing.price < price_floor(listing.beds):
        return RuleResult("reject", BELOW_PRICE_FLOOR_REASON)
    # Per-bedroom luxury ceiling: not a scam, just out of scope for an
    # apartment-market dataset -- a distinct reason code from implausible_price
    # since this is an exclusion, not a plausibility failure.
    if listing.price is not None and listing.price > luxury_price_cap(listing.beds):
        return RuleResult("reject", ABOVE_PRICE_CAP_REASON)
    if _WIRE.search(wide_text):
        return RuleResult("reject", "wire_transfer")
    if _ABSENT_LANDLORD.search(wide_text):
        return RuleResult("reject", "absent_landlord")
    # Off-platform contact funnel with zero photos. Title+body only (unchanged
    # semantics) -- a short formal attrs field is not the offplatform-pivot
    # signal this rule targets.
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
    # Beds/baths text-vs-field mismatch: the opening sentence's claimed count
    # contradicts the structured field -- a reused template body. Checked before
    # attrs_noise so a clear structural contradiction isn't masked by it.
    if _beds_baths_text_mismatch(listing):
        return RuleResult("ambiguous", "beds_baths_text_mismatch")
    # Template-noise score: forged-broker near-miss vocab or generator junk
    # punctuation in the free-text attrs (or body). Never auto-reject -- it's a
    # narrow noise signal, not proof, and false rejects are unrecoverable (§6).
    if _attrs_noise(wide_text):
        return RuleResult("ambiguous", "attrs_noise")
    # Advance-fee language ("holding fee", "processing deposit", ...): common in
    # legit PM copy too, so this only ever defers to the LLM.
    if _ADVANCE_FEE.search(wide_text):
        return RuleResult("ambiguous", "advance_fee_review")
    # Narrative/contact scam-tell scan: classic scam narratives (keys-by-
    # courier, sight-unseen+payment, deposit-before-viewing, deployed/remote-
    # payment absentee stories) reject; softer single tells (trust-vocab
    # selling point, relocation+contact-only, application redirect) defer to
    # the LLM. Comp-independent -- catches a scam priced AT market.
    signal = narrative_scam_signal(wide_text)
    if signal is not None:
        decision, reason = signal
        return RuleResult(decision, reason)
    # Comps-based below-market signal. Provenance decides how hard we push: a
    # neighborhood x beds comp is trustworthy enough to reject at a tighter
    # band; a citywide fallback is weaker, so both its reject and ambiguous
    # bands sit further out (see factor comments above). Runs BEFORE
    # auto-PASS so a photos+plausible-price scam can't skip the LLM.
    if comp is not None and listing.price is not None:
        if comp.is_citywide:
            if listing.price < BELOW_MARKET_CITYWIDE_REJECT_FACTOR * comp.median:
                return RuleResult("reject", BELOW_MARKET_CITYWIDE_SCAM_REASON)
            if listing.price < BELOW_MARKET_CITYWIDE_FACTOR * comp.median:
                return RuleResult("ambiguous", "below_market_citywide")
        else:
            if listing.price <= BELOW_MARKET_REJECT_FACTOR * comp.median:
                return RuleResult("reject", BELOW_MARKET_SCAM_REASON)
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
        # Evasive off-platform pivot ("message their phone number"): dodges
        # _EMAIL/_PHONE outright, so it only ever demotes an auto-pass -- never
        # feeds a reject path.
        if _OFFPLATFORM_EVASIVE.search(wide_text):
            return RuleResult("ambiguous", "offplatform_evasive")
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


def is_ring_shaped(group_shape: dict) -> bool:
    """True when a CL-flagged seed's shared repost_group (sweep.py's guardrail
    (a)) is farm-shaped rather than a legit sequential relist: repost-group
    matching links CONCURRENT duplicates (a farm posting one unit as many at
    once) the same way it chains sequential relists (one unit reposted over
    time), so group membership alone can't tell them apart -- concurrency must
    be checked too, unlike is_farm_shaped above. Requires BOTH: members whose
    active windows overlap (or share a posting date), AND either >=2 hoods or
    a >FARM_PRICE_SPREAD ask -- price spread alone suffices (the live incident:
    two concurrent posts, one hood, $510 apart). ``group_shape`` is
    persist.repost_group_shape's {n_distinct_hoods, price_spread, concurrent}."""
    return bool(group_shape.get("concurrent")) and (
        group_shape.get("n_distinct_hoods", 0) >= 2
        or group_shape.get("price_spread", 0) > FARM_PRICE_SPREAD)
