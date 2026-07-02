"""Two-stage scam gate (DESIGN §5). Deterministic rules first; the ambiguous
middle goes to a pluggable LLM backend (see scam/backend.py). The LLM call is
batched — all ambiguous listings in a cycle resolve in one backend invocation."""
from __future__ import annotations

import structlog

from ..models import ParsedListing, Verdict
from . import backend as backend_mod
from . import llm, rules

log = structlog.get_logger(__name__)


def _final(r: rules.RuleResult, v: llm.LLMVerdict | None) -> Verdict:
    if r.decision in ("reject", "pass"):
        return Verdict(r.decision, "rule", r.reason_code)
    # Ambiguous → LLM verdict (v is always set for ambiguous listings).
    assert v is not None
    if v.verdict == "scam":
        return Verdict("reject", "llm", v.reason_code, v.confidence)
    # 'clean' or 'needs_review' (fail-open) → pass.
    reason = v.reason_code if v.verdict == "clean" else "needs_review_failopen"
    return Verdict("pass", "llm", reason, v.confidence)


def classify_batch(reqs: list[tuple[ParsedListing, int | None]],
                   backend: backend_mod.Backend) -> list[Verdict]:
    """Gate a batch of listings, batching the LLM call for the ambiguous ones."""
    results = [rules.evaluate(li, comp) for li, comp in reqs]
    ambiguous = [i for i, r in enumerate(results) if r.decision == "ambiguous"]
    verdicts: list[llm.LLMVerdict | None] = [None] * len(reqs)
    if ambiguous:
        for i, v in zip(ambiguous, backend.classify([reqs[i] for i in ambiguous])):
            verdicts[i] = v
    return [_final(results[i], verdicts[i]) for i in range(len(reqs))]


def classify(listing: ParsedListing, comp_median: int | None = None,
             llm_client=None) -> Verdict:
    """Single-listing convenience wrapper (SDK/api path). See classify_batch."""
    backend = backend_mod.ApiBackend(client=llm_client)
    return classify_batch([(listing, comp_median)], backend)[0]
