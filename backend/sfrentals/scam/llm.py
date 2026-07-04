"""Stage-2 scam classification via Claude Haiku (DESIGN §5).

Only the ambiguous middle reaches here. Structured verdict via a tool schema.
Fail-open: any API/parse failure returns 'needs_review' (the gate treats that
as PASS — an infra outage must not mass-reject legit posts, which are
unrecoverable §6).
"""
from __future__ import annotations

import structlog

from ..config import settings
from ..models import ParsedListing
from . import rules

log = structlog.get_logger(__name__)

_TOOL = {
    "name": "record_verdict",
    "description": "Record the scam classification for a rental listing.",
    "input_schema": {
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": ["clean", "scam"]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason_code": {"type": "string"},
        },
        "required": ["verdict", "confidence", "reason_code"],
    },
}

_SYSTEM = (
    "You are a fraud filter for a San Francisco rental site sourced from "
    "Craigslist. Classify a single listing as 'clean' or 'scam'.\n\n"
    "A 'scam' verdict REQUIRES at least one HARD scam signal that is actually "
    "present in the text:\n"
    "- pressure to move contact off-platform (text / WhatsApp / Telegram / a "
    "personal email instead of replying on-platform)\n"
    "- wire / Zelle / Venmo / gift-card / crypto payment requests\n"
    "- refusing, dodging, or making excuses to avoid an in-person viewing\n"
    "- demanding ID, deposit, or first month BEFORE any viewing\n"
    "- absent-landlord / overseas-owner stories\n"
    "- stolen or stock-photo tells, or generic copy with zero specifics\n"
    "- manufactured urgency ('act now', 'many applicants waiting')\n\n"
    "A suspicious or below-market PRICE is NEVER sufficient on its own. Price "
    "screening already ran upstream; if the only concern is the price, the "
    "verdict is 'clean'. Do not speculate about market rates beyond the comp "
    "line provided with the listing.\n\n"
    "Fail SAFE: a rejected listing is deleted permanently and can never be "
    "recovered, whereas a missed scam is just one bad listing a user can "
    "ignore. When genuinely uncertain, verdict 'clean'.\n\n"
    "Call record_verdict with your decision, a 0-1 confidence, and a short "
    "snake_case reason_code."
)


class LLMVerdict:
    __slots__ = ("verdict", "confidence", "reason_code")

    def __init__(self, verdict: str, confidence: float, reason_code: str):
        self.verdict = verdict
        self.confidence = confidence
        self.reason_code = reason_code


# Fail-open sentinel: any backend error maps here (the gate treats it as PASS).
FAILOPEN = LLMVerdict("needs_review", 0.0, "llm_error")


def verdict_from(d: dict) -> LLMVerdict:
    """Coerce a raw verdict dict (from SDK tool_use input or CLI JSON)."""
    return LLMVerdict(
        str(d.get("verdict", "needs_review")),
        float(d.get("confidence", 0.0)),
        str(d.get("reason_code", "unspecified")),
    )


def _prompt(listing: ParsedListing, comp: rules.Comp | None) -> str:
    if comp is None:
        comp_line = ("no comp available for this area/size — do not speculate "
                     "about market rates\n")
    elif comp.is_citywide:
        # Citywide fallback: label it so the model doesn't read a thin-hood
        # median as a firm local rate.
        comp_line = (
            f"citywide median rent for {listing.beds}BR: ${comp.median} "
            "(neighborhood sample too thin; price context only — not a scam signal)\n"
        )
    else:
        comp_line = (
            f"neighborhood median rent for {listing.beds}BR here: ${comp.median} "
            "(price context only — not a scam signal)\n"
        )
    return (
        f"{comp_line}price: {listing.price}\nbeds: {listing.beds}\n"
        f"images: {listing.image_count}\n\n"
        f"TITLE: {listing.title}\n\nBODY:\n{(listing.body or '')[:4000]}"
    )


def classify(listing: ParsedListing, comp: rules.Comp | None = None,
             client=None) -> LLMVerdict:
    """Return a structured verdict; fail-open to 'needs_review' on any error."""
    if client is None:
        if not settings.anthropic_api_key:
            log.warning("llm_no_api_key")
            return LLMVerdict("needs_review", 0.0, "no_api_key")
        import anthropic  # lazy: keep import cost off the hot path
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    try:
        msg = client.messages.create(
            model=settings.llm_model,
            max_tokens=256,
            system=_SYSTEM,
            tools=[_TOOL],
            tool_choice={"type": "tool", "name": "record_verdict"},
            messages=[{"role": "user", "content": _prompt(listing, comp)}],
        )
        for block in msg.content:
            if getattr(block, "type", None) == "tool_use":
                return verdict_from(block.input)
        log.warning("llm_no_tool_use", post_id=listing.cl_post_id)
        return LLMVerdict("needs_review", 0.0, "no_tool_use")
    except Exception as exc:  # fail-open
        log.warning("llm_error", post_id=listing.cl_post_id, err=str(exc))
        return LLMVerdict("needs_review", 0.0, "llm_error")
