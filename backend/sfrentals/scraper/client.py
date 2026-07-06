"""Polite HTTP client for Craigslist (DESIGN §4).

Sequential, single User-Agent, jittered 2-3s spacing (or robots.txt
Crawl-delay if longer), exponential backoff on transient errors, robots.txt
rule honoring, and abort on repeated 403s (block signal).
"""
from __future__ import annotations

import random
import time
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
import structlog

from ..config import settings

log = structlog.get_logger(__name__)


class BlockedError(RuntimeError):
    """Raised when Craigslist returns repeated 403s — treat run as 'blocked'."""


class RobotsDisallowed(RuntimeError):
    """Raised when robots.txt forbids fetching a URL for our User-Agent."""


class PoliteClient:
    """Rate-limited, backoff-retrying wrapper over httpx.Client."""

    def __init__(self, cfg=settings, sleep=time.sleep, transport=None):
        self._cfg = cfg
        self._sleep = sleep
        self._consecutive_403 = 0
        self._first_request = True
        self._robots: dict[str, RobotFileParser] = {}  # origin -> parsed rules
        self._crawl_delay = 0.0  # seconds; folded into _pace via max()
        self._client = httpx.Client(
            headers={
                "User-Agent": cfg.user_agent,
                "From": "bryce.capuano@gmail.com",
            },
            timeout=cfg.request_timeout_s,
            follow_redirects=True,
            transport=transport,  # injectable for tests (httpx.MockTransport)
        )

    def __enter__(self) -> "PoliteClient":
        return self

    def __exit__(self, *exc) -> None:
        self._client.close()

    def _pace(self) -> None:
        # Skip the delay before the very first request of a run.
        if self._first_request:
            self._first_request = False
            return
        jittered = random.uniform(self._cfg.min_delay_s, self._cfg.max_delay_s)
        self._sleep(max(jittered, self._crawl_delay))

    def _robots_for(self, url: str) -> RobotFileParser:
        """Fetch + cache (per host, for this client's lifetime) robots.txt
        rules for url's origin. Fetch/parse failures fail OPEN (empty ruleset
        -> allow-all): Craigslist has no blanket disallow on scraped paths, so
        a missing/unreachable robots.txt must never hard-fail the scrape."""
        parts = urlsplit(url)
        origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
        if origin in self._robots:
            return self._robots[origin]

        parser = RobotFileParser()
        robots_url = f"{origin}/robots.txt"
        try:
            resp = self._client.get(robots_url)
            lines = resp.text.splitlines() if resp.status_code < 400 else []
        except httpx.TransportError as exc:
            log.warning("robots_fetch_failed", url=robots_url, err=str(exc))
            lines = []
        parser.parse(lines)
        self._robots[origin] = parser
        return parser

    def get(self, url: str, **params) -> httpx.Response:
        """GET with pacing + retry. Raises BlockedError on repeated 403s,
        RobotsDisallowed if robots.txt forbids this URL for our User-Agent."""
        if self._cfg.respect_robots:
            parser = self._robots_for(url)
            if not parser.can_fetch(self._cfg.user_agent, url):
                raise RobotsDisallowed(f"robots.txt disallows fetch: {url}")
            delay = parser.crawl_delay(self._cfg.user_agent)
            self._crawl_delay = float(delay) if delay else 0.0

        for attempt in range(1, self._cfg.max_retries + 1):
            self._pace()
            try:
                resp = self._client.get(url, params=params or None)
            except httpx.TransportError as exc:
                log.warning("transport_error", url=url, attempt=attempt, err=str(exc))
                if attempt == self._cfg.max_retries:
                    raise
                self._sleep(2 ** attempt)
                continue

            if resp.status_code == 403:
                self._consecutive_403 += 1
                log.warning("http_403", url=url, streak=self._consecutive_403)
                if self._consecutive_403 >= self._cfg.block_threshold:
                    raise BlockedError(f"{self._consecutive_403} consecutive 403s")
                self._sleep(2 ** attempt)
                continue

            self._consecutive_403 = 0
            if resp.status_code in (429, 500, 502, 503, 504):
                log.warning("http_retryable", url=url, code=resp.status_code, attempt=attempt)
                if attempt == self._cfg.max_retries:
                    resp.raise_for_status()
                self._sleep(2 ** attempt)
                continue
            return resp

        raise RuntimeError("unreachable")  # pragma: no cover
