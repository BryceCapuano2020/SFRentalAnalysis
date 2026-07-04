"""Two-stage scam gate (DESIGN §5). Deterministic rules first; the ambiguous
middle goes to a pluggable LLM backend (see scam/backend.py). The LLM call is
batched — all ambiguous listings in a cycle resolve in one backend invocation."""
from __future__ import annotations

import structlog

from ..config import settings
from ..models import ParsedListing, Verdict
from . import backend as backend_mod
from . import llm, rules
from .context import ScamContext

log = structlog.get_logger(__name__)

# Reason code stamped on a fail-open PASS: the LLM couldn't render a verdict
# (CLI/API failure) so the ambiguous listing is admitted unjudged. Counted per
# cycle so a blind gate surfaces as a 'degraded' run instead of staying green.
FAILOPEN_REASON = "needs_review_failopen"


def _final(r: rules.RuleResult, v: llm.LLMVerdict | None) -> Verdict:
    if r.decision in ("reject", "pass"):
        return Verdict(r.decision, "rule", r.reason_code)
    # Ambiguous → LLM verdict (v is always set for ambiguous listings).
    assert v is not None
    if v.verdict == "scam":
        # Verdict semantics never change on confidence (DESIGN §5: low-confidence
        # scam still rejects) — this only tags the ledger row for audit/tuning.
        reason = v.reason_code
        if v.confidence < settings.scam_lowconf_threshold:
            reason += "_lowconf"
        return Verdict("reject", "llm", reason, v.confidence)
    # 'clean' or 'needs_review' (fail-open) → pass.
    reason = v.reason_code if v.verdict == "clean" else FAILOPEN_REASON
    return Verdict("pass", "llm", reason, v.confidence)


def classify_batch(ctxs: list[ScamContext],
                   backend: backend_mod.Backend) -> list[Verdict]:
    """Gate a batch of listings, batching the LLM call for the ambiguous ones.
    The rule outcome rides in each ``ctx.rule`` (computed once by the pipeline)."""
    ambiguous = [i for i, c in enumerate(ctxs) if c.rule.decision == "ambiguous"]
    verdicts: list[llm.LLMVerdict | None] = [None] * len(ctxs)
    if ambiguous:
        for i, v in zip(ambiguous, backend.classify([ctxs[i] for i in ambiguous])):
            verdicts[i] = v
            if v.signals:  # audit trail for calibration tuning
                log.info("llm_signals", post_id=ctxs[i].listing.cl_post_id,
                         reason=v.reason_code, signals=v.signals)
    return [_final(ctxs[i].rule, verdicts[i]) for i in range(len(ctxs))]


def classify(listing: ParsedListing, comp: rules.Comp | None = None,
             llm_client=None) -> Verdict:
    """Single-listing convenience wrapper (SDK/api path). See classify_batch.

    Builds a bare context (no corpus dup signals — those need the DB); the
    pipeline path assembles the full evidence via persist.build_scam_context."""
    ppsf = (listing.price / listing.sqft
            if listing.price and listing.sqft else None)
    ctx = ScamContext(listing, comp, rules.evaluate(listing, comp),
                      price_per_sqft=ppsf)
    backend = backend_mod.ApiBackend(client=llm_client)
    return classify_batch([ctx], backend)[0]
