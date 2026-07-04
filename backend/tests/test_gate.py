from types import SimpleNamespace

from sfrentals.models import ParsedListing
from sfrentals.scam import gate


def mk(**kw) -> ParsedListing:
    base = dict(cl_post_id=1, subarea="sfc", url="u", title="Cozy studio",
                body="Text me at 415-555-1212 for a tour.", price=2200, beds=0,
                image_count=3)
    base.update(kw)
    return ParsedListing(**base)


class FakeClient:
    """Mimics anthropic.Anthropic().messages.create → tool_use verdict."""

    def __init__(self, verdict="clean", confidence=0.9, reason="looks_fine", raise_exc=None):
        self._v = verdict
        self._c = confidence
        self._r = reason
        self._raise = raise_exc
        self.calls = 0
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **_):
        self.calls += 1
        if self._raise:
            raise self._raise
        block = SimpleNamespace(
            type="tool_use",
            input={"verdict": self._v, "confidence": self._c, "reason_code": self._r},
        )
        return SimpleNamespace(content=[block])


def test_rule_reject_short_circuits_llm():
    client = FakeClient()
    v = gate.classify(mk(body="Pay via Zelle now."), llm_client=client)
    assert v.decision == "reject" and v.stage == "rule"
    assert client.calls == 0  # LLM never invoked


def test_rule_pass_short_circuits_llm():
    client = FakeClient()
    v = gate.classify(mk(body="Great sunny unit, hardwood floors."), llm_client=client)
    assert v.decision == "pass" and v.stage == "rule"
    assert client.calls == 0


def test_ambiguous_goes_to_llm_and_passes_on_clean():
    client = FakeClient(verdict="clean")
    v = gate.classify(mk(), llm_client=client)  # phone + photos → ambiguous
    assert client.calls == 1
    assert v.decision == "pass" and v.stage == "llm"


def test_ambiguous_llm_scam_rejects():
    client = FakeClient(verdict="scam", confidence=0.4, reason="bait")
    v = gate.classify(mk(), llm_client=client)
    assert v.decision == "reject" and v.stage == "llm" and v.confidence == 0.4


def test_llm_failure_fails_open_to_pass():
    client = FakeClient(raise_exc=RuntimeError("api down"))
    v = gate.classify(mk(), llm_client=client)
    assert v.decision == "pass" and v.reason_code == "needs_review_failopen"


# --- confidence -> review cadence (low-confidence scam is tagged, not softened) ---

def test_lowconf_scam_still_rejects_but_tags_reason():
    # Below settings.scam_lowconf_threshold (0.5): verdict is unchanged (reject —
    # DESIGN §5 false-negative aversion), reason_code gets an audit tag.
    client = FakeClient(verdict="scam", confidence=0.4, reason="bait")
    v = gate.classify(mk(), llm_client=client)
    assert v.decision == "reject" and v.reason_code == "bait_lowconf"


def test_highconf_scam_reason_untagged():
    client = FakeClient(verdict="scam", confidence=0.6, reason="bait")
    v = gate.classify(mk(), llm_client=client)
    assert v.decision == "reject" and v.reason_code == "bait"


def test_lowconf_clean_never_tagged():
    client = FakeClient(verdict="clean", confidence=0.1, reason="looks_fine")
    v = gate.classify(mk(), llm_client=client)
    assert v.decision == "pass" and v.reason_code == "looks_fine"
