"""Dead-man's-switch heartbeat pings (operability, zero in-process alerting
otherwise). Convention (healthchecks.io/cronitor): pinging ``<url>`` signals
success, pinging ``<url>/fail`` signals failure. The *absence* of a ping is
what actually alerts (monitor-side missed-checkin) -- this survives total
process/network/host death, unlike anything raised in-process.

Optional + fail-safe by construction: no URL configured is a no-op, and a
ping that itself errors (network down, monitor unreachable, timeout) is
swallowed -- a monitoring feature must never break the thing it monitors.
Stdlib-only (urllib), matching config.py's "no framework needed here".
"""
from __future__ import annotations

import urllib.request

import structlog

log = structlog.get_logger(__name__)

_TIMEOUT_S = 5.0


def ping(url: str | None, *, ok: bool, name: str) -> None:
    """Best-effort heartbeat ping; never raises. No-op if ``url`` is unset."""
    if not url:
        return
    target = url if ok else f"{url.rstrip('/')}/fail"
    try:
        with urllib.request.urlopen(target, timeout=_TIMEOUT_S):
            pass
        log.info("heartbeat_ok" if ok else "heartbeat_failed", name=name)
    except Exception as exc:  # noqa: BLE001 — a dead monitor must never break the caller
        log.warning("heartbeat_ping_error", name=name, ok=ok, err=str(exc))
