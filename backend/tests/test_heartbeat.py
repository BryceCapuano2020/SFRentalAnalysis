"""Unit tests for the dead-man's-switch heartbeat helper (no DB, no network:
urlopen is always mocked)."""
from sfrentals import heartbeat


class _FakeUrlOpen:
    def __init__(self, exc=None):
        self.calls: list[str] = []
        self._exc = exc

    def __call__(self, url, timeout=None):
        self.calls.append(url)
        if self._exc:
            raise self._exc
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def test_ping_noop_when_url_unset(monkeypatch):
    monkeypatch.setattr(
        heartbeat.urllib.request, "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not fetch")))
    heartbeat.ping(None, ok=True, name="scrape")
    heartbeat.ping("", ok=False, name="scrape")  # falsy -- also a no-op


def test_ping_success_hits_bare_url(monkeypatch):
    fake = _FakeUrlOpen()
    monkeypatch.setattr(heartbeat.urllib.request, "urlopen", fake)
    heartbeat.ping("https://hc-ping.com/tok", ok=True, name="scrape")
    assert fake.calls == ["https://hc-ping.com/tok"]


def test_ping_failure_hits_fail_suffix(monkeypatch):
    fake = _FakeUrlOpen()
    monkeypatch.setattr(heartbeat.urllib.request, "urlopen", fake)
    heartbeat.ping("https://hc-ping.com/tok", ok=False, name="scrape")
    assert fake.calls == ["https://hc-ping.com/tok/fail"]


def test_ping_error_is_swallowed_not_raised(monkeypatch):
    monkeypatch.setattr(
        heartbeat.urllib.request, "urlopen",
        _FakeUrlOpen(exc=OSError("monitor unreachable")))
    heartbeat.ping("https://hc-ping.com/tok", ok=True, name="scrape")  # must not raise
