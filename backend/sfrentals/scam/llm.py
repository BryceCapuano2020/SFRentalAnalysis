"""Stage-2 scam classification via Claude Haiku (DESIGN §5).

Only the ambiguous middle reaches here. Structured verdict via a tool schema.
Fail-open: any API/parse failure returns 'needs_review' (the gate treats that
as PASS — an infra outage must not mass-reject legit posts, which are
unrecoverable §6).
"""
from __future__ import annotations

import re

import structlog

from ..config import settings
from . import rules
from .context import ScamContext

log = structlog.get_logger(__name__)

# reason_code is attacker-influenced (the LLM reads listing title/body) and
# surfaces publicly on /api/stats/scam-reasons — constrain it to the same
# snake_case shape every rules.py reason code already uses, so a prompt
# injection can't smuggle arbitrary text onto that panel.
_REASON_CODE_RE = re.compile(r"^[a-z0-9_]{1,48}$")

# Vision cap (per listing, settings.max_images_per_listing). The per-batch
# image-bearing cap lives in backend.py (it owns the loop that enforces it).
# Default 2 keeps a price-anomaly check cheap.

_TOOL = {
    "name": "record_verdict",
    "description": "Record the scam classification for a rental listing.",
    "input_schema": {
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": ["clean", "scam"]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason_code": {"type": "string"},
            "signals": {
                "type": "array",
                "items": {"type": "string"},
                "description": "corroborating scam signals you actually observed "
                               "(empty when none) — the audit trail for tuning",
            },
        },
        "required": ["verdict", "confidence", "reason_code"],
    },
}

_SYSTEM = (
    "You are a fraud filter for a San Francisco rental site sourced from "
    "Craigslist. Classify a single listing as 'clean' or 'scam'.\n\n"
    "HARD scam signals — any ONE present in the text is sufficient for 'scam':\n"
    "- pressure to move contact off-platform (text / WhatsApp / Telegram / a "
    "personal email instead of replying on-platform), including an evasive "
    "self-referential contact instruction that names no actual channel (e.g. "
    "'message their phone number' with no number ever given)\n"
    "- wire / Zelle / Venmo / gift-card / crypto payment requests\n"
    "- refusing or dodging an in-person viewing; demanding ID, deposit, or first "
    "month BEFORE any viewing\n"
    "- absent-landlord / overseas-owner stories\n"
    "- stolen or stock-photo tells, or generic copy with zero unit specifics\n"
    "- manufactured urgency ('act now', 'many applicants waiting')\n"
    "- identical or near-identical body or photos reused by another active "
    "listing — regardless of price — especially at a different price or in a "
    "different neighborhood (template-farm behavior); a same-unit relist at "
    "ONE price and ONE location is NOT this signal\n\n"
    "PRICE + CORROBORATION. A below-market price ALONE is still NEVER sufficient "
    "to convict — but a DEEP discount PLUS even ONE weak corroborating tell now "
    "is. The comp median given to you below is already outlier-trimmed, so trust "
    "it: when the ask is a deep discount versus a NEIGHBORHOOD comp (roughly "
    "≤ 55-60% of that median), that is STRONG evidence on its own, and "
    "'scam' is justified once you ALSO see ANY ONE of:\n"
    "- thin, generic, or boilerplate copy (no floor, no cross-street, no real "
    "amenities, no unit specifics)\n"
    "- a stock-photo or overly staged feel inconsistent with the rock-bottom ask\n"
    "- a contact-only or off-platform push, even a soft one\n"
    "- manufactured urgency or pressure language\n"
    "- no in-person showing offered\n"
    "- sparse specifics generally\n"
    "- template-farm dup signals: the same body or photos repeated across "
    "neighborhoods or at varied prices\n"
    "A deep discount versus a CITYWIDE comp (thinner-sample, price-context-only) "
    "is a weaker signal than a neighborhood one — but no longer 'not a signal at "
    "all': weigh it as light corroboration alongside another tell, not as strong "
    "evidence on its own.\n"
    "GUARDRAIL: a deep discount on an otherwise COMPLETE, specific, photo-rich, "
    "plausible listing — including a stated rent-controlled, BMR, or "
    "income-restricted unit — can still be 'clean'. Do not speculate about "
    "market rates beyond the comp line provided; when genuinely uncertain, "
    "default 'clean' (see FAIL SAFE).\n"
    "Absent a deep discount, or absent any corroborating tell at all, price is "
    "not a scam signal.\n\n"
    "FABRICATED AUTHORITY + CORROBORATION. A broker/agent name that misspells a "
    "trust word (e.g. 'Wuthorized' for 'authorized'), an invented-looking "
    "license format, or fee text corrupted with stray symbols (/||, ::) is NEVER "
    "sufficient ALONE — genuine listings have typos too. It IS a scam signal "
    "when paired with ANY other tell: duplication (reused body/photos), an "
    "evasive off-platform contact pivot, or a price anomaly versus the comp.\n\n"
    "COUNTER-SIGNAL: broken English, ALL CAPS, or terse/sparse copy ALONE is "
    "common in genuine listings from small landlords and non-native English "
    "speakers — it is NEVER by itself a scam signal.\n\n"
    "CALIBRATION:\n"
    "- $1,585 furnished 2BR near Dolores Park, neighborhood 2BR median $3,800 "
    "(42% of median — deep discount), generic copy, no unit specifics -> scam "
    "(the deep discount alone was already strong evidence; the "
    "generic-furnished tell confirms it).\n"
    "- $2,600 1BR in Bayview, neighborhood median $4,300 (60% of median — also "
    "a deep discount), but the listing states 'rent-controlled unit, tenant "
    "relocating,' with an exact floor, cross-street, several real photos, and a "
    "scheduled in-person open house -> clean (GUARDRAIL: the discount is fully "
    "explained by a plausible provenance on an otherwise complete, specific "
    "listing).\n"
    "- Two listings, identical body, posted the same day at $2,245 and $2,755 "
    "(neither a deep discount), broker name misspells 'authorized' with an "
    "implausible license number, closing line 'message their phone number' with "
    "no number given -> scam (template-farm duplication + fabricated authority "
    "+ evasive contact, independent of price).\n"
    "- ALL-CAPS terse broken-English ad, a specific cross-street named, a real "
    "phone number given, and photos present -> clean (sparse/broken copy alone, "
    "with real specifics and a genuine contact channel, is not a signal).\n\n"
    "FAIL SAFE: a 'scam' verdict now soft-hides the listing REVERSIBLY, but a "
    "wrong hide still buries a real home, so when genuinely uncertain, verdict "
    "'clean'.\n\n"
    "Call record_verdict with your decision, a 0-1 confidence, a short "
    "snake_case reason_code, and the `signals` you actually observed."
)

# Appended to the user text when photos are attached (API/vision path only).
_VISION_NOTE = (
    "photos attached — check for staging / watermark / stock-photo tells "
    "inconsistent with the ask."
)


class LLMVerdict:
    __slots__ = ("verdict", "confidence", "reason_code", "signals")

    def __init__(self, verdict: str, confidence: float, reason_code: str,
                 signals: list[str] | None = None):
        self.verdict = verdict
        self.confidence = confidence
        self.reason_code = reason_code
        self.signals = signals or []


# Fail-open sentinel: any backend error maps here (the gate treats it as PASS).
FAILOPEN = LLMVerdict("needs_review", 0.0, "llm_error")


def verdict_from(d: dict) -> LLMVerdict:
    """Coerce a raw verdict dict (from SDK tool_use input or CLI JSON)."""
    raw = d.get("signals")
    signals = [str(s) for s in raw] if isinstance(raw, list) else []
    reason_code = str(d.get("reason_code", "unspecified"))
    if not _REASON_CODE_RE.match(reason_code):
        reason_code = "unspecified"
    return LLMVerdict(
        str(d.get("verdict", "needs_review")),
        float(d.get("confidence", 0.0)),
        reason_code,
        signals,
    )


def _redact_contact(text: str) -> str:
    """Strip emails/phones before they reach a third-party LLM. Legal prudence
    only — reuses the rules gate's detectors (rules.redact_contact); storage/
    serve paths are untouched since this runs on the LLM-bound copy, never on
    ``li.body`` itself."""
    return rules.redact_contact(text)


def _comp_line(ctx: ScamContext) -> str:
    comp, beds = ctx.comp, ctx.listing.beds
    if comp is None:
        return ("no comp available for this area/size — do not speculate about "
                "market rates")
    if comp.is_citywide:
        # Citywide fallback: label it so the model doesn't read a thin-hood
        # median as a firm local rate.
        return (f"citywide median rent for {beds}BR: ${comp.median} "
                "(neighborhood sample too thin; price context only — not a scam signal)")
    return (f"neighborhood median rent for {beds}BR here: ${comp.median} "
            "(price context only — not a scam signal)")


def _prompt(ctx: ScamContext) -> str:
    """Render the evidence bundle compactly. Corpus signal lines are emitted
    only when the signal is actually present — an absent signal is silence, not
    a noise line the model has to discount."""
    li = ctx.listing
    lines = [_comp_line(ctx)]

    price_line = f"price: ${li.price}" if li.price is not None else "price: unknown"
    if ctx.comp and li.price and ctx.comp.median:
        price_line += f" ({round(100 * li.price / ctx.comp.median)}% of the median above)"
    lines.append(price_line)
    if ctx.price_per_sqft is not None:
        lines.append(f"price/sqft: ${ctx.price_per_sqft:.2f} (SF typically ~$4-6/sqft)")
    lines.append(f"beds: {li.beds}    photos: {li.image_count}")
    lines.append(f"rules flagged: {ctx.reason_code or 'ambiguous'}")
    if ctx.attrs_excerpt:
        lines.append(f"listing attrs (broker/fees): {ctx.attrs_excerpt}")

    bd = ctx.body_dup or {}
    if bd.get("n_matches"):
        extra = ""
        if bd.get("n_distinct_hoods", 0) > 1:
            extra += f" across {bd['n_distinct_hoods']} neighborhoods"
        if bd.get("price_spread"):
            extra += f", asking-price spread ${bd['price_spread']}"
        lines.append(f"body reused by {bd['n_matches']} other active listing(s)"
                     f"{extra} (template-farm tell)")
    img = ctx.image_dup or {}
    if img.get("n_matches"):
        extra = (f" across {img['n_distinct_hoods']} neighborhoods"
                 if img.get("n_distinct_hoods", 0) > 1 else "")
        lines.append(f"photos reused by {img['n_matches']} other active listing(s)"
                     f"{extra} (stolen/stock-photo tell)")
    if ctx.repost_group_size > 0:
        lines.append(f"reposted/duplicated {ctx.repost_group_size}x at this "
                     "location (repost tell)")
    bad = ctx.batch_dup or {}
    if bad.get("n_matches"):
        extra = ""
        if bad.get("n_distinct_hoods", 0) > 1:
            extra += f" across {bad['n_distinct_hoods']} neighborhoods"
        if bad.get("price_spread"):
            extra += f", asking-price spread ${bad['price_spread']}"
        lines.append(f"{bad['n_matches']} near-identical listing(s) arrived in "
                     f"this same scrape batch{extra} (template-farm tell)")

    body = _redact_contact((li.body or "")[:4000])
    title = _redact_contact(li.title or "")
    return "\n".join(lines) + f"\n\nTITLE: {title}\n\nBODY:\n{body}"


def _content(ctx: ScamContext, attach_images: bool):
    """User-message content: plain text, or text + URL-source image blocks when
    the caller opts in (price-driven ambiguity with photos). Images are
    URL-sourced — the model fetches them; we never download."""
    text = _prompt(ctx)
    if not (attach_images and ctx.vision_eligible and ctx.image_urls):
        return text
    urls = ctx.image_urls[:settings.max_images_per_listing]
    return [{"type": "text", "text": f"{text}\n\n{_VISION_NOTE}"}] + [
        {"type": "image", "source": {"type": "url", "url": u}} for u in urls
    ]


def classify(ctx: ScamContext, client=None,
             attach_images: bool = False) -> LLMVerdict:
    """Return a structured verdict; fail-open to 'needs_review' on any error."""
    if client is None:
        if not settings.anthropic_api_key:
            log.warning("llm_no_api_key")
            return LLMVerdict("needs_review", 0.0, "no_api_key")
        import anthropic  # lazy: keep import cost off the hot path
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    post_id = ctx.listing.cl_post_id
    try:
        msg = client.messages.create(
            model=settings.llm_model,
            max_tokens=256,
            system=_SYSTEM,
            tools=[_TOOL],
            tool_choice={"type": "tool", "name": "record_verdict"},
            messages=[{"role": "user", "content": _content(ctx, attach_images)}],
        )
        for block in msg.content:
            if getattr(block, "type", None) == "tool_use":
                return verdict_from(block.input)
        log.warning("llm_no_tool_use", post_id=post_id)
        return LLMVerdict("needs_review", 0.0, "no_tool_use")
    except Exception as exc:  # fail-open
        log.warning("llm_error", post_id=post_id, err=str(exc))
        return LLMVerdict("needs_review", 0.0, "llm_error")
