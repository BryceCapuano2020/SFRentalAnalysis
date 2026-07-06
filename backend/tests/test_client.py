"""PoliteClient robots.txt honoring (finding L2): allowed/disallowed paths,
Crawl-delay folded into pacing, and fail-open on a missing/unreachable
robots.txt. Uses an injected httpx.MockTransport + a sleep spy -- no network.

NOTE: the full PoliteClient suite (403 backoff, retries, block threshold)
lands separately under finding A1; this file stays scoped to robots.txt.
"""
from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from sfrentals.config import settings
from sfrentals.scraper.client import PoliteClient, RobotsDisallowed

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
