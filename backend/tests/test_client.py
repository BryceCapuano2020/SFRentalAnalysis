"""PoliteClient tests: robots.txt honoring (finding L2) -- allowed/disallowed
paths, Crawl-delay folded into pacing, fail-open on a missing/unreachable
robots.txt -- plus the ban-avoidance core (finding A1) -- 403-streak ->
BlockedError, exponential backoff + give-up on retryable statuses, request
pacing, and non-retryable status/transport-error handling. Uses an injected
httpx.MockTransport + a sleep spy throughout -- no network, no real sleeps.
"""
from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from sfrentals.config import settings
from sfrentals.scraper.client import BlockedError, PoliteClient, RobotsDisallowed

BASE = "https://sfbay.craigslist.org"


def _cfg(**overrides):
    # Fast test pacing: exercise the max(jitter, crawl_delay) fold without
    # depending on the production 2-3s window.
    defaults = dict(min_delay_s=0.1, max_delay_s=0.2, respect_robots=True)
    return replace(settings, **{**defaults, **overrides})


def _client(handler, **cfg_overrides):
    calls: list[float] = []
    pc = PoliteClient(cfg=_cfg(**cfg_overrides), sleep=calls.append,
                       transport=httpx.MockTransport(handler))
    return pc, calls


def _robots(body: str, status: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(status, text=body)
        return httpx.Response(200, text="ok")
    return handler


def test_allowed_path_fetches_normally():
    pc, _ = _client(_robots("User-agent: *\nDisallow: /private\n"))
    resp = pc.get(f"{BASE}/apa/d/123.html")
    assert resp.status_code == 200
    assert resp.text == "ok"


def test_disallowed_path_raises_without_fetching():
    fetched = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        fetched.append(request.url.path)
        return httpx.Response(200, text="should not happen")

    pc = PoliteClient(cfg=_cfg(), sleep=lambda d: None,
                       transport=httpx.MockTransport(handler))
    with pytest.raises(RobotsDisallowed):
        pc.get(f"{BASE}/private/x.html")
    assert fetched == []  # disallowed URL was never actually requested


def test_crawl_delay_folds_into_pacing_via_max():
    pc, sleeps = _client(_robots("User-agent: *\nCrawl-delay: 5\n"))
    pc.get(f"{BASE}/apa/d/1.html")   # first request: pacing skipped
    pc.get(f"{BASE}/apa/d/2.html")   # second: max(jitter in [0.1,0.2], 5) == 5
    assert sleeps == [5.0]


def test_missing_robots_fails_open():
    """A 404 robots.txt (no blanket disallow) must not block real requests."""
    pc, _ = _client(_robots("not found", status=404))
    resp = pc.get(f"{BASE}/apa/d/1.html")
    assert resp.status_code == 200


def test_unreachable_robots_fails_open():
    """A transport-level failure fetching robots.txt fails open, same as 404."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, text="ok")

    pc = PoliteClient(cfg=_cfg(), sleep=lambda d: None,
                       transport=httpx.MockTransport(handler))
    resp = pc.get(f"{BASE}/apa/d/1.html")
    assert resp.status_code == 200


def test_respect_robots_false_skips_check_entirely():
    """Config escape hatch: disabling respect_robots ignores Disallow rules."""
    pc, _ = _client(_robots("User-agent: *\nDisallow: /private\n"),
                     respect_robots=False)
    resp = pc.get(f"{BASE}/private/x.html")
    assert resp.status_code == 200


# --- finding A1: ban-avoidance core (403 streak, backoff, pacing) ----------
# respect_robots=False throughout: robots handling is covered above and is
# orthogonal to the retry/backoff/pacing logic under test here.

def _sequence(*statuses: int, body: str = "ok"):
    """Transport that returns `statuses` in order, then repeats the last one.
    Returns (handler, calls) where calls["n"] is the request count."""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        i = min(calls["n"], len(statuses) - 1)
        calls["n"] += 1
        return httpx.Response(statuses[i], text=body)

    return handler, calls


def _fixed_client(handler, **cfg_overrides):
    """Like _client, but pins min/max delay equal so pacing is deterministic
    (random.uniform(a, a) == a) and disables robots checks by default."""
    overrides = {"min_delay_s": 0.0, "max_delay_s": 0.0, "respect_robots": False,
                 **cfg_overrides}
    calls: list[float] = []
    pc = PoliteClient(cfg=_cfg(**overrides), sleep=calls.append,
                       transport=httpx.MockTransport(handler))
    return pc, calls


def test_403_streak_reaching_threshold_raises_blocked_error():
    handler, req_calls = _sequence(403)  # every request 403s
    pc, _ = _fixed_client(handler, block_threshold=3, max_retries=5)
    with pytest.raises(BlockedError):
        pc.get(f"{BASE}/apa/d/1.html")
    # aborts as soon as the streak hits the threshold -- doesn't burn
    # through the remaining retry budget.
    assert req_calls["n"] == 3


def test_403_streak_reset_by_success_does_not_raise():
    """A non-403 response resets the streak, so two bursts of sub-threshold
    403s (each followed by a success) never accumulate to the threshold."""
    handler, req_calls = _sequence(403, 403, 200, 403, 403, 200)
    pc, _ = _fixed_client(handler, block_threshold=3, max_retries=3)
    resp1 = pc.get(f"{BASE}/apa/d/1.html")
    resp2 = pc.get(f"{BASE}/apa/d/2.html")
    assert resp1.status_code == 200
    assert resp2.status_code == 200
    assert req_calls["n"] == 6  # both calls consumed their full 403,403,200


def test_backoff_doubles_then_gives_up_on_exhausted_retries():
    """3x 503 (== max_retries) exhausts the retry budget: exponential
    backoff (2**attempt) between tries, then the final attempt's
    resp.raise_for_status() propagates instead of retrying forever."""
    handler, req_calls = _sequence(503)
    pc, sleeps = _fixed_client(handler, max_retries=3)
    with pytest.raises(httpx.HTTPStatusError):
        pc.get(f"{BASE}/apa/d/1.html")
    assert req_calls["n"] == 3
    # attempt1: pace skipped (first request ever) -> backoff 2**1
    # attempt2: pace (0.0) -> backoff 2**2
    # attempt3: pace (0.0) -> raise_for_status (no further sleep)
    assert sleeps == [2, 0.0, 4, 0.0]


def test_transient_retry_then_success_returns_200():
    handler, req_calls = _sequence(500, 200)
    pc, sleeps = _fixed_client(handler, max_retries=3)
    resp = pc.get(f"{BASE}/apa/d/1.html")
    assert resp.status_code == 200
    assert resp.text == "ok"
    assert req_calls["n"] == 2
    assert sleeps == [2, 0.0]  # backoff before the retry, then pace, then success


def test_pacing_spaces_successive_requests():
    """Plain pacing on the normal (non-robots) path: first request of a run
    skips the delay, every subsequent one sleeps the configured window."""
    handler, _ = _sequence(200)
    pc, sleeps = _fixed_client(handler, min_delay_s=1.234, max_delay_s=1.234)
    resp1 = pc.get(f"{BASE}/apa/d/1.html")
    resp2 = pc.get(f"{BASE}/apa/d/2.html")
    assert resp1.status_code == 200 and resp2.status_code == 200
    assert sleeps == [1.234]


def test_non_retryable_status_returned_without_retry_or_raise():
    """A status outside the 403/retryable set (e.g. 404) is handed back to
    the caller as-is -- no retry, no exception."""
    handler, req_calls = _sequence(404)
    pc, sleeps = _fixed_client(handler, max_retries=3)
    resp = pc.get(f"{BASE}/apa/d/1.html")
    assert resp.status_code == 404
    assert req_calls["n"] == 1
    assert sleeps == []


def test_transport_error_retries_then_propagates():
    """A transport-level failure (e.g. connection refused) retries with the
    same exponential backoff as retryable statuses, then re-raises once
    max_retries is exhausted."""
    req_calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        req_calls["n"] += 1
        raise httpx.ConnectError("boom", request=request)

    pc, sleeps = _fixed_client(handler, max_retries=3)
    with pytest.raises(httpx.ConnectError):
        pc.get(f"{BASE}/apa/d/1.html")
    assert req_calls["n"] == 3
    assert sleeps == [2, 0.0, 4, 0.0]
