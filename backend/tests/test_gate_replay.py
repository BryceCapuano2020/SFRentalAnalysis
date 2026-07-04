"""Gate replay/regression harness (DESIGN §5, §6).

Fixture corpus in fixtures/gate_cases/*.json locks in the two live template-farm
scams (rule-PASSED before the comp-dedup fix landed) and a set of hard-negative
legit populations that sit right next to the rules' trip-wires. Every future
tightening of rules.py or the LLM prompt is checked against this corpus so a
fix for one scam can't silently start rejecting real listings.

Tier 1 (this file, pure/CI): replay every fixture through rules.evaluate.
Tier 2 (this file, gated on `claude` on PATH): replay the ambiguous ones through
the real ClaudeCliBackend, matching test_scam_backend.py's live-smoke skip.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from sfrentals.models import ParsedListing
from sfrentals.scam import rules
from sfrentals.scam.backend import ClaudeCliBackend
from sfrentals.scam.context import ScamContext

CASES_DIR = Path(__file__).parent / "fixtures" / "gate_cases"


@dataclass(frozen=True)
class GateCase:
    name: str
    listing: ParsedListing
    comp: rules.Comp | None
    dup_signal: dict
    label: str            # 'scam' | 'legit'
    expected_rule: rules.RuleResult
    notes: str


def _load_case(path: Path) -> GateCase:
    raw = json.loads(path.read_text())
    comp = raw["comp"]
    return GateCase(
        name=path.stem,
        listing=ParsedListing(**raw["listing"]),
        comp=rules.Comp(comp["median"], is_citywide=comp["is_citywide"]) if comp else None,
        dup_signal=raw.get("dup_signal") or {},
        label=raw["label"],
        expected_rule=rules.RuleResult(**raw["expected_rule"]),
        notes=raw["notes"],
    )


def load_gate_cases() -> list[GateCase]:
    """Load every fixture in fixtures/gate_cases/, sorted for stable test IDs."""
    return [_load_case(p) for p in sorted(CASES_DIR.glob("*.json"))]


CASES = load_gate_cases()


def _ctx(case: GateCase) -> ScamContext:
    """Build a ScamContext from a case's dup_signal block (tier-2 evidence)."""
    return ScamContext(
        case.listing, case.comp, case.expected_rule,
        body_dup=case.dup_signal.get("body_dup", {}),
        repost_group_size=case.dup_signal.get("repost_group_size", 0),
    )


# --- Tier 1: deterministic rules replay (pure, CI, no DB, no LLM) ---

@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_rule_replay_matches_expected(case: GateCase):
    got = rules.evaluate(case.listing, case.comp)
    assert (got.decision, got.reason_code) == \
        (case.expected_rule.decision, case.expected_rule.reason_code), (
            f"{case.name}: rules.evaluate() drifted from its locked expectation "
            f"-- got {got!r}, want {case.expected_rule!r}. {case.notes}"
        )


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_no_legit_case_ever_rejected(case: GateCase):
    if case.label != "legit":
        pytest.skip("scam case")
    got = rules.evaluate(case.listing, case.comp)
    assert got.decision != "reject", (
        f"{case.name}: a legit hard-negative was auto-rejected ({got.reason_code}) "
        f"-- false rejects are unrecoverable (DESIGN §6). {case.notes}"
    )


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_no_scam_farm_case_ever_passes(case: GateCase):
    if case.label != "scam":
        pytest.skip("legit case")
    got = rules.evaluate(case.listing, case.comp)
    assert got.decision != "pass", (
        f"{case.name}: a known template-farm scam auto-PASSED the rule gate -- "
        f"this is the exact live incident this corpus exists to prevent. {case.notes}"
    )


# --- Tier 2: real ClaudeCliBackend replay (gated on `claude` on PATH) ---

@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not on PATH")
def test_live_llm_never_condemns_legit_hard_negatives():
    legit = [c for c in CASES if c.label == "legit"]
    ctxs = [_ctx(c) for c in legit]
    out = ClaudeCliBackend(binary="claude").classify(ctxs)
    bad = [(c.name, v.verdict, v.reason_code)
           for c, v in zip(legit, out) if v.verdict != "clean"]
    assert not bad, (
        f"LLM wrongly condemned legit hard-negative(s): {bad} "
        "-- a stage-2 false 'scam' verdict is an unrecoverable false reject (DESIGN §6)."
    )


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not on PATH")
@pytest.mark.xfail(
    reason="prompt cannot yet convict template farms at plausible prices -- "
           "C8 prompt enrichment flips this to a hard assertion",
    strict=False,
)
def test_live_llm_convicts_template_farm_scams():
    scams = [c for c in CASES if c.label == "scam"]
    ctxs = [_ctx(c) for c in scams]
    out = ClaudeCliBackend(binary="claude").classify(ctxs)
    assert all(v.verdict == "scam" for v in out)
