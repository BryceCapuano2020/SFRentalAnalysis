"""Per-listing evidence bundle for the stage-2 LLM (DESIGN §5).

The rules hand the ambiguous middle to the LLM; ``ScamContext`` is the evidence
that travels with it — the comp (with provenance), the rule that flagged it, and
corpus dup/repost signals — so the model can *corroborate* a price anomaly
instead of guessing. The pipeline assembles it (it owns the DB); backends stay
DB-free and only read it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..models import ParsedListing
from . import rules

# Ambiguous reasons whose suspicion is price-driven — the only cases where the
# listing photos add signal (luxury staging / stock-photo tells inconsistent
# with the ask). Text-suspicion cases (shared-space, etc.) don't need vision.
PRICE_RELATED_REASONS = frozenset(
    {"below_market_review", "below_market_citywide", "implausible_price_per_sqft"}
)


@dataclass
class ScamContext:
    """Evidence for one listing.

    Built for EVERY parsed listing so the gate can read ``rule`` uniformly. The
    corpus signals (``body_dup``/``image_dup``/``repost_group_size``) are
    populated for every non-rejected row — persist.build_scam_context also
    demotes a rule-PASS to ambiguous when its own dup evidence is farm-shaped
    (see rules.is_farm_shaped) so a template farm can't rule-pass unread.
    Rule-reject rows never persist and skip the corpus queries entirely.

    ``batch_dup`` is the same-cycle counterpart: fingerprint.
    demote_batch_duplicates fills it (and re-demotes the rule) when a
    listing's farm-shaped twin arrived in this SAME scrape batch, so there's
    no persisted row yet for the DB-side corpus queries above to find.
    """

    listing: ParsedListing
    comp: rules.Comp | None
    rule: rules.RuleResult
    price_per_sqft: float | None = None
    repost_group_size: int = 0  # other active/recent listings that repost-match
    body_dup: dict = field(default_factory=dict)   # n_matches/n_distinct_hoods/price_spread
    image_dup: dict = field(default_factory=dict)  # n_matches/n_distinct_hoods
    batch_dup: dict = field(default_factory=dict)  # n_matches/n_distinct_hoods/price_spread (same-cycle)
    attrs_excerpt: str = ""  # redacted broker/fee free-text (rules._FREETEXT_ATTR_KEYS)

    @property
    def reason_code(self) -> str:
        return self.rule.reason_code

    @property
    def image_urls(self) -> list[str]:
        return self.listing.image_urls

    @property
    def vision_eligible(self) -> bool:
        """Attach photos only for price-driven ambiguity (see PRICE_RELATED_REASONS)."""
        return self.reason_code in PRICE_RELATED_REASONS
