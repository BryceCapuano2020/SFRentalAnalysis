"""Runner CLI wiring: `migrate` owns schema DDL; `once`/`serve` cycles never
re-run it (REVIEW.md P2 — the future least-privilege DB writer role can't run
DDL, so the per-cycle path must not depend on it). Pure unit tests: all
collaborators are monkeypatched, no DB needed."""
from sfrentals import runner


def _spy(monkeypatch, target, name):
    calls = []
    monkeypatch.setattr(target, name, lambda *a, **k: calls.append((a, k)) or object())
    return calls


def test_once_skips_schema_bootstrap_but_checks_backend(monkeypatch):
    migrate_calls = _spy(monkeypatch, runner.migrate, "run")
    seed_calls = _spy(monkeypatch, runner.neighborhoods, "seed")
    backend_calls = _spy(monkeypatch, runner.scam_backend, "resolve")
    cycle_calls = []
    monkeypatch.setattr(runner, "run_cycle", lambda *a, **k: cycle_calls.append((a, k)))

    runner.main(["once"])

    assert migrate_calls == [] and seed_calls == []  # no DDL/reference-data seed
    assert len(backend_calls) == 1                    # runtime prep still runs
    assert len(cycle_calls) == 1


def test_migrate_command_runs_schema_bootstrap_only(monkeypatch):
    migrate_calls = _spy(monkeypatch, runner.migrate, "run")
    monkeypatch.setattr(runner, "connect", lambda *a, **k: _NullConn())
    seed_calls = _spy(monkeypatch, runner.neighborhoods, "seed")
    backend_calls = _spy(monkeypatch, runner.scam_backend, "resolve")
    cycle_calls = []
    monkeypatch.setattr(runner, "run_cycle", lambda *a, **k: cycle_calls.append((a, k)))

    runner.main(["migrate"])

    assert len(migrate_calls) == 1 and len(seed_calls) == 1
    assert backend_calls == [] and cycle_calls == []  # not a cycle: no LLM check/run


def test_serve_command_bootstraps_schema_once_then_serves(monkeypatch):
    migrate_calls = _spy(monkeypatch, runner.migrate, "run")
    monkeypatch.setattr(runner, "connect", lambda *a, **k: _NullConn())
    seed_calls = _spy(monkeypatch, runner.neighborhoods, "seed")
    serve_calls = []
    monkeypatch.setattr(runner, "serve", lambda: serve_calls.append(True))

    runner.main(["serve"])

    assert len(migrate_calls) == 1 and len(seed_calls) == 1  # schema bootstrap once
    assert serve_calls == [True]


def test_serve_checks_backend_before_scheduling(monkeypatch):
    backend_calls = _spy(monkeypatch, runner.scam_backend, "resolve")

    class _StubScheduler:
        def __init__(self, timezone=None):
            pass

        def add_job(self, *a, **k):
            pass

        def start(self):
            pass

    monkeypatch.setattr(runner, "BlockingScheduler", _StubScheduler)
    monkeypatch.setattr(runner, "_cycle", lambda: None)

    runner.serve()

    assert len(backend_calls) == 1


class _NullConn:
    """No-op context manager standing in for `connect()`'s real connection."""

    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False
