"""Stage-2 LLM prompt-construction tests: hard-signal gating, comp grounding,
and fail-safe framing. The SDK call itself is exercised in test_scam_backend."""
from sfrentals.models import ParsedListing
from sfrentals.scam import llm, rules


def mk(price=3400, beds=2, title="Bright 2BR", body="Open house Thu",
       image_count=4):
    return ParsedListing(cl_post_id=1, subarea="sfc", url="u1", title=title,
                         body=body, price=price, beds=beds,
                         image_count=image_count)


def test_system_prompt_requires_hard_signal_and_gates_price():
    s = llm._SYSTEM.lower()
    # A scam verdict needs a HARD signal, not price alone.
    assert "hard" in s and "require" in s
    assert "off-platform" in s
    assert "wire" in s and ("zelle" in s or "gift-card" in s)
    # Price alone is explicitly never sufficient.
    assert "price" in s and "never" in s
    # Fail-safe / permanent-loss framing biases toward clean when uncertain.
    assert "permanent" in s or "recover" in s
    assert "uncertain" in s and "clean" in s


def test_prompt_grounds_hood_comp_when_available():
    p = llm._prompt(mk(beds=2), comp=rules.Comp(6000, is_citywide=False))
    assert "$6000" in p
    assert "2BR" in p           # comp is bound to the bedroom count
    assert "neighborhood" in p  # hood provenance labeled
    assert "citywide" not in p.lower()


def test_prompt_labels_citywide_fallback_provenance():
    # Fallback comps must read as citywide, not a firm local rate, and say why.
    p = llm._prompt(mk(beds=2), comp=rules.Comp(4100, is_citywide=True))
    low = p.lower()
    assert "$4100" in p and "2BR" in p
    assert "citywide" in low
    assert "thin" in low  # explains the neighborhood sample was insufficient


def test_prompt_states_no_comp_and_forbids_speculation_when_absent():
    p = llm._prompt(mk(), comp=None)
    low = p.lower()
    assert "no comp" in low
    assert "speculate" in low
