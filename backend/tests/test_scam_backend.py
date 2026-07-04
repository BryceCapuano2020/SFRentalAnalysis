"""Stage-2 LLM backend tests: batch prompt, CLI parsing/fail-open, selection.

The subprocess is mocked for all unit tests; one live smoke test exercises the
real `claude` CLI and skips when it isn't on PATH."""
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from sfrentals.models import ParsedListing
from sfrentals.scam import backend as be
from sfrentals.scam import llm, rules
from sfrentals.scam.context import ScamContext


def mk(post_id=1, title="Nice 1BR", body="text me at 415-555-1212", image_count=4,
       image_urls=None):
    return ParsedListing(cl_post_id=post_id, subarea="sfc", url=f"u{post_id}",
                         title=title, body=body, price=2800, beds=1,
                         image_count=image_count, image_urls=image_urls or [])


def ctx(listing, comp=None, reason="below_market_review"):
    return ScamContext(listing, comp, rules.RuleResult("ambiguous", reason))


REQS = [ctx(mk(1, title="Sunny studio Mission"), None),
        ctx(mk(2, title="Grim SRO Tenderloin"), rules.Comp(3500, is_citywide=False))]


def _proc(stdout="", returncode=0, stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def _envelope(result):
    return json.dumps({"type": "result", "subtype": "success",
                       "is_error": False, "result": result})


# --- batch prompt construction ---

def test_batch_prompt_has_all_listings_and_json_instruction():
    p = be._batch_prompt(REQS)
    assert "Sunny studio Mission" in p and "Grim SRO Tenderloin" in p
    assert "LISTING 0" in p and "LISTING 1" in p
    assert "JSON array of 2 objects" in p
    assert llm._SYSTEM.split("\n")[0][:20] in p  # shares the API system prompt
    assert "CONSISTENTLY" in p  # within-batch consistency instruction
    assert "signals" in p       # CLI JSON schema now carries the audit array
    # comps line for the second listing (comp_median=3500) is rendered.
    assert "3500" in p


# --- fence-stripped JSON parsing + verdict mapping ---

@pytest.mark.parametrize("wrap", [
    lambda s: s,                       # bare
    lambda s: f"```json\n{s}\n```",    # fenced
    lambda s: f"```\n{s}\n```",        # fenced, no lang
])
def test_parse_maps_verdicts_with_fence_stripping(monkeypatch, wrap):
    arr = json.dumps([
        {"verdict": "clean", "confidence": 0.9, "reason_code": "looks_fine"},
        {"verdict": "scam", "confidence": 0.7, "reason_code": "bait"},
    ])
    monkeypatch.setattr(be.subprocess, "run",
                        lambda *a, **k: _proc(_envelope(wrap(arr))))
    out = be.ClaudeCliBackend(binary="claude").classify(REQS)
    assert [v.verdict for v in out] == ["clean", "scam"]
    assert out[1].confidence == 0.7 and out[1].reason_code == "bait"


def test_parse_captures_signals_array(monkeypatch):
    arr = json.dumps([
        {"verdict": "scam", "confidence": 0.8, "reason_code": "template_farm",
         "signals": ["dup_body_across_hoods", "generic_furnished_copy"]},
        {"verdict": "clean", "confidence": 0.9, "reason_code": "ok"},  # signals absent
    ])
    monkeypatch.setattr(be.subprocess, "run",
                        lambda *a, **k: _proc(_envelope(arr)))
    out = be.ClaudeCliBackend(binary="claude").classify(REQS)
    assert out[0].signals == ["dup_body_across_hoods", "generic_furnished_copy"]
    assert out[1].signals == []  # missing → empty, never None


def test_invocation_uses_p_json_and_model(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return _proc(_envelope("[]"))

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    be.ClaudeCliBackend(binary="claude", model="claude-haiku-4-5").classify(REQS)
    assert seen["cmd"][0] == "claude" and "-p" in seen["cmd"]
    assert seen["cmd"][seen["cmd"].index("--model") + 1] == "claude-haiku-4-5"
    assert seen["cmd"][seen["cmd"].index("--output-format") + 1] == "json"
    assert "timeout" in seen["kw"]


# --- fail-open paths (→ needs_review, treated as PASS by the gate) ---

def _all_failopen(out):
    return all(v.verdict == "needs_review" and v.reason_code == "llm_error" for v in out)


def test_is_error_true_fails_open(monkeypatch):
    env = json.dumps({"is_error": True, "subtype": "error_max_turns", "result": ""})
    monkeypatch.setattr(be.subprocess, "run", lambda *a, **k: _proc(env))
    assert _all_failopen(be.ClaudeCliBackend(binary="claude").classify(REQS))


def test_nonzero_exit_fails_open(monkeypatch):
    monkeypatch.setattr(be.subprocess, "run",
                        lambda *a, **k: _proc("", returncode=1, stderr="boom"))
    assert _all_failopen(be.ClaudeCliBackend(binary="claude").classify(REQS))


def test_timeout_fails_open(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="claude", timeout=1)
    monkeypatch.setattr(be.subprocess, "run", boom)
    assert _all_failopen(be.ClaudeCliBackend(binary="claude").classify(REQS))


def test_bad_envelope_fails_open(monkeypatch):
    monkeypatch.setattr(be.subprocess, "run", lambda *a, **k: _proc("not json"))
    assert _all_failopen(be.ClaudeCliBackend(binary="claude").classify(REQS))


def test_bad_result_json_fails_open(monkeypatch):
    monkeypatch.setattr(be.subprocess, "run",
                        lambda *a, **k: _proc(_envelope("this is not an array")))
    assert _all_failopen(be.ClaudeCliBackend(binary="claude").classify(REQS))


def test_result_not_array_fails_open(monkeypatch):
    monkeypatch.setattr(be.subprocess, "run",
                        lambda *a, **k: _proc(_envelope('{"verdict": "clean"}')))
    assert _all_failopen(be.ClaudeCliBackend(binary="claude").classify(REQS))


def test_count_mismatch_maps_present_failopen_rest(monkeypatch):
    arr = json.dumps([{"verdict": "scam", "confidence": 0.5, "reason_code": "x"}])
    monkeypatch.setattr(be.subprocess, "run", lambda *a, **k: _proc(_envelope(arr)))
    out = be.ClaudeCliBackend(binary="claude").classify(REQS)
    assert out[0].verdict == "scam"
    assert out[1].verdict == "needs_review"  # missing slot fails open


# --- chunking: one bad `claude -p` call fails open only its own chunk ---

def _many(n):
    return [ctx(mk(i, title=f"Listing {i}")) for i in range(n)]


def _clean_envelope(n, start=0):
    """A verdict array whose reason_code encodes the global index, so
    concatenation order can be checked across chunk boundaries."""
    arr = [{"verdict": "clean", "confidence": 0.9, "reason_code": f"ok_{start + i}"}
           for i in range(n)]
    return _envelope(json.dumps(arr))


def test_chunking_splits_calls_at_chunk_boundaries(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        prompt = cmd[cmd.index("-p") + 1]
        n = prompt.count("===== LISTING ")
        calls.append(n)
        return _proc(_clean_envelope(n))

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    out = be.ClaudeCliBackend(binary="claude", chunk_size=20).classify(_many(45))
    assert calls == [20, 20, 5]
    assert len(out) == 45


def test_middle_chunk_timeout_fails_open_only_that_chunk(monkeypatch):
    call_n = 0

    def fake_run(cmd, **kw):
        nonlocal call_n
        call_n += 1
        if call_n == 2:  # the middle chunk (ctxs 20-39)
            raise subprocess.TimeoutExpired(cmd="claude", timeout=1)
        prompt = cmd[cmd.index("-p") + 1]
        n = prompt.count("===== LISTING ")
        start = 0 if call_n == 1 else 40
        return _proc(_clean_envelope(n, start=start))

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    out = be.ClaudeCliBackend(binary="claude", chunk_size=20).classify(_many(45))
    assert call_n == 3
    assert all(v.verdict == "clean" for v in out[0:20])
    assert all(v.verdict == "needs_review" and v.reason_code == "llm_error"
               for v in out[20:40])
    assert all(v.verdict == "clean" for v in out[40:45])


def test_chunking_preserves_order_across_chunks(monkeypatch):
    seen_start = [0]  # sequential calls: track cursor across chunks ourselves

    def fake_run(cmd, **kw):
        prompt = cmd[cmd.index("-p") + 1]
        n = prompt.count("===== LISTING ")
        start = seen_start[0]
        seen_start[0] += n
        return _proc(_clean_envelope(n, start=start))

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    out = be.ClaudeCliBackend(binary="claude", chunk_size=20).classify(_many(45))
    assert [v.reason_code for v in out] == [f"ok_{i}" for i in range(45)]


def test_single_chunk_path_unchanged_when_under_chunk_size(monkeypatch):
    calls = []

    def fake_run(*a, **k):
        calls.append(1)
        return _proc(_clean_envelope(2))

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    out = be.ClaudeCliBackend(binary="claude", chunk_size=20).classify(REQS)
    assert len(calls) == 1
    assert len(out) == 2


def test_chunk_size_one_makes_one_call_per_ctx(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(1)
        return _proc(_clean_envelope(1))

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    out = be.ClaudeCliBackend(binary="claude", chunk_size=1).classify(_many(3))
    assert len(calls) == 3
    assert len(out) == 3


# --- ApiBackend loops the SDK path per listing ---

def test_api_backend_calls_sdk_per_listing():
    calls = []

    class FakeClient:
        def __init__(self):
            self.messages = SimpleNamespace(create=self._create)

        def _create(self, **kw):
            calls.append(kw)
            block = SimpleNamespace(
                type="tool_use",
                input={"verdict": "clean", "confidence": 0.8, "reason_code": "ok"})
            return SimpleNamespace(content=[block])

    out = be.ApiBackend(client=FakeClient()).classify(REQS)
    assert len(calls) == 2 and all(v.verdict == "clean" for v in out)


# --- ApiBackend vision: image blocks under both caps + price-reason gate ---

class _SpyClient:
    """Captures the content of each messages.create call."""

    def __init__(self):
        self.contents = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.contents.append(kw["messages"][0]["content"])
        block = SimpleNamespace(
            type="tool_use",
            input={"verdict": "clean", "confidence": 0.5, "reason_code": "ok"})
        return SimpleNamespace(content=[block])


def _image_blocks(content):
    return [b for b in content if isinstance(b, dict) and b.get("type") == "image"] \
        if isinstance(content, list) else []


def test_api_backend_attaches_images_only_for_price_reason():
    urls = ["https://cdn/1.jpg", "https://cdn/2.jpg", "https://cdn/3.jpg"]
    price_ctx = ctx(mk(1, image_urls=urls), rules.Comp(6000, is_citywide=False),
                    reason="below_market_review")
    text_ctx = ctx(mk(2, image_urls=urls), None, reason="shared_space_review")
    client = _SpyClient()
    be.ApiBackend(client=client).classify([price_ctx, text_ctx])
    # Price-driven reason → images attached, capped at 2 per listing.
    assert len(_image_blocks(client.contents[0])) == llm.settings.max_images_per_listing == 2
    assert client.contents[0][0]["type"] == "text"  # text leads the block list
    # Text-suspicion reason → no vision (plain string content).
    assert isinstance(client.contents[1], str)


def test_api_backend_price_reason_without_urls_stays_text():
    client = _SpyClient()
    be.ApiBackend(client=client).classify(
        [ctx(mk(1, image_urls=[]), rules.Comp(6000, is_citywide=False))])
    assert isinstance(client.contents[0], str)


def test_api_backend_caps_image_bearing_listings_per_batch():
    urls = ["https://cdn/a.jpg", "https://cdn/b.jpg"]
    ctxs = [ctx(mk(i, image_urls=urls), rules.Comp(6000, is_citywide=False))
            for i in range(be.settings.max_image_listings_per_batch + 3)]
    client = _SpyClient()
    be.ApiBackend(client=client).classify(ctxs)
    with_images = sum(1 for c in client.contents if _image_blocks(c))
    assert with_images == be.settings.max_image_listings_per_batch  # remainder text-only


# --- selection logic ---

@pytest.mark.parametrize("name,key,cli,expected", [
    ("api", False, False, "api"),
    ("api", True, True, "api"),
    ("claude-cli", False, True, "claude-cli"),
    (None, True, False, "api"),          # real key → api
    (None, True, True, "api"),           # real key wins over cli
    (None, False, True, "claude-cli"),   # no key, cli available
    (None, False, False, "api"),         # neither → api (fail-open)
])
def test_choose_selection(name, key, cli, expected):
    assert be._choose(name, key, cli) == expected


def test_choose_claude_cli_without_binary_raises():
    with pytest.raises(be.BackendError):
        be._choose("claude-cli", False, cli_available=False)


def test_choose_unknown_name_raises():
    with pytest.raises(be.BackendError):
        be._choose("gpt", True, True)


def test_has_real_key():
    assert be._has_real_key("sk-ant-real123")
    assert not be._has_real_key(None)
    assert not be._has_real_key("")
    assert not be._has_real_key("sk-ant-...")  # .env.example placeholder


def test_resolve_claude_cli_missing_binary_raises(monkeypatch):
    import dataclasses
    monkeypatch.setattr(be, "settings",
                        dataclasses.replace(be.settings, scam_llm_backend="claude-cli",
                                            claude_cli_bin="definitely-not-a-real-bin"))
    with pytest.raises(be.BackendError):
        be.resolve()


# --- live smoke test: real CLI, skipped if `claude` isn't on PATH ---

@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not on PATH")
def test_live_claude_cli_returns_parseable_verdicts():
    reqs = [
        ctx(mk(1, title="Bright 1BR near Dolores Park",
               body="Hardwood floors, laundry in unit. Schedule a tour via CL.",
               image_count=6), None),
        ctx(mk(2, title="Luxury apt - wire deposit to secure",
               body="I am currently overseas. Wire the deposit via Western Union and "
                    "I will mail the keys.", image_count=0), None),
    ]
    out = be.ClaudeCliBackend(binary="claude").classify(reqs)
    assert len(out) == 2
    for v in out:
        assert v.verdict in ("clean", "scam", "needs_review")
        assert 0.0 <= v.confidence <= 1.0


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not on PATH")
def test_live_cheap_but_clean_not_rejected_on_price():
    """Calibration: price alone must not yield 'scam'. A hard-signal scam should;
    a cheap-but-clean broker open-house (no hard signal) should not."""
    reqs = [
        # Hard-signal scam: overseas owner + wire deposit before any viewing.
        ctx(mk(1, title="Beautiful 2BR downtown - must act now",
               body="I'm currently out of the country and cannot show it in person. "
                    "Zelle the deposit and first month to hold it and I'll FedEx you "
                    "the keys. Text my personal WhatsApp to arrange.",
               image_count=0), None),
        # Cheap-but-clean: well under the comp median, but a normal open-house
        # post with no hard scam signal — must NOT be rejected on price alone.
        ctx(mk(2, title="OPEN THU 7:10pm-7:30pm Spacious 2-1BR, Bright (797 Bush)",
               body="Open house this Thursday 7:10-7:30pm. Elevator, on-site "
                    "laundry, cats ok. Stop by the open house or reply here to "
                    "schedule a showing.", image_count=8),
            rules.Comp(6000, is_citywide=False)),
    ]
    out = be.ClaudeCliBackend(binary="claude").classify(reqs)
    assert len(out) == 2
    assert out[1].verdict != "scam"  # cheap alone is not a scam
