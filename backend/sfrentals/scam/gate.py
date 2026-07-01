"""Two-stage scam gate (DESIGN §5). Combines deterministic rules with the
Haiku fallback for the ambiguous middle."""
from __future__ import annotations

import structlog

from ..models import ParsedListing, Verdict
from . import llm, rules

log = structlog.get_logger(__name__)


def classify(listing: ParsedListing, comp_median: int | None = None,
             llm_client=None) -> Verdict:
    """Return the final gate verdict (decision = 'pass' | 'reject')."""
    r = rules.evaluate(listing, comp_median)
    if r.decision in ("reject", "pass"):
        return Verdict(r.decision, "rule", r.reason_code)

    # Ambiguous → Haiku.
    v = llm.classify(listing, comp_median, client=llm_client)
    if v.verdict == "scam":
        return Verdict("reject", "llm", v.reason_code, v.confidence)
    # 'clean' or 'needs_review' (fail-open) → pass.
    reason = v.reason_code if v.verdict == "clean" else "needs_review_failopen"
    return Verdict("pass", "llm", reason, v.confidence)
