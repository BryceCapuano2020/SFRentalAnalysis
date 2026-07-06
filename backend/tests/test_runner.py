"""Runner CLI wiring: `migrate` owns schema DDL; `once`/`serve` cycles never
re-run it (REVIEW.md P2 — the future least-privilege DB writer role can't run
DDL, so the per-cycle path must not depend on it). Pure unit tests: all
collaborators are monkeypatched, no DB needed."""
import dataclasses

from sfrentals import runner


def _spy(monkeypatch, target, name):
    calls = []
    # Returns [] (not a generic object()): migrate.run's real return type is
    # list[str], and bootstrap_schema now feeds it straight into
    # migrate.matview_migrations(), which iterates it.
    monkeypatch.setattr(target, name, lambda *a, **k: calls.append((a, k)) or [])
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


# --- matview ownership: warn-vs-auto-reapply (Finding A2) -------------------
# CREATE MATERIALIZED VIEW always sets owner = current user, so a DROP+CREATE
# matview migration resets ownership away from sfr_writer every time it runs
# under sfr_migrate. sfr_migrate can't fix this itself (see roles.sql), so
# bootstrap_schema must either loudly warn or -- if an opt-in superuser DSN is
# configured -- auto-fix it. These tests never touch a real DB: matview
# detection is a pure grep over the migration files, and `log` (structlog,
# printed rather than routed through stdlib logging -- caplog can't see it)
# is spied on directly instead.

class _LogSpy:
    def __init__(self):
        self.calls = []  # (level, event, kwargs)

    def info(self, event, **kw):
        self.calls.append(("info", event, kw))

    def warning(self, event, **kw):
        self.calls.append(("warning", event, kw))

    def exception(self, event, **kw):
        self.calls.append(("exception", event, kw))

    def warnings(self):
        return [event for level, event, kw in self.calls if level == "warning"]


def _with_superuser_dsn(monkeypatch, dsn):
    monkeypatch.setattr(runner, "settings", dataclasses.replace(runner.settings, database_url_superuser=dsn))


def test_matview_migration_warns_when_no_superuser_dsn(monkeypatch):
    monkeypatch.setattr(runner.migrate, "matview_migrations", lambda applied: ["0021_dedupe_neighborhood_stats"])
    _with_superuser_dsn(monkeypatch, None)
    reapply_calls = []
    monkeypatch.setattr(runner.migrate, "reapply_matview_ownership", lambda dsn: reapply_calls.append(dsn))
    log_spy = _LogSpy()
    monkeypatch.setattr(runner, "log", log_spy)

    runner._handle_matview_ownership(["0021_dedupe_neighborhood_stats"])

    assert reapply_calls == []  # no superuser DSN -> never attempts the fix
    assert any("ACTION REQUIRED" in event for event in log_spy.warnings())


def test_matview_migration_auto_reapplies_with_superuser_dsn(monkeypatch):
    monkeypatch.setattr(runner.migrate, "matview_migrations", lambda applied: ["0021_dedupe_neighborhood_stats"])
    _with_superuser_dsn(monkeypatch, "postgresql://super@host/db")
    reapply_calls = []
    monkeypatch.setattr(runner.migrate, "reapply_matview_ownership", lambda dsn: reapply_calls.append(dsn))
    log_spy = _LogSpy()
    monkeypatch.setattr(runner, "log", log_spy)

    runner._handle_matview_ownership(["0021_dedupe_neighborhood_stats"])

    assert reapply_calls == ["postgresql://super@host/db"]
    assert log_spy.warnings() == []  # fixed automatically, no human-facing warning needed


def test_matview_migration_falls_back_to_warning_when_reapply_fails(monkeypatch):
    monkeypatch.setattr(runner.migrate, "matview_migrations", lambda applied: ["0021_dedupe_neighborhood_stats"])
    _with_superuser_dsn(monkeypatch, "postgresql://super@host/db")

    def _boom(dsn):
        raise RuntimeError("insufficient_privilege")
    monkeypatch.setattr(runner.migrate, "reapply_matview_ownership", _boom)
    log_spy = _LogSpy()
    monkeypatch.setattr(runner, "log", log_spy)

    runner._handle_matview_ownership(["0021_dedupe_neighborhood_stats"])  # must not raise

    assert any("ACTION REQUIRED" in event for event in log_spy.warnings())  # falls back to the warning


def test_non_matview_migration_is_silent(monkeypatch):
    monkeypatch.setattr(runner.migrate, "matview_migrations", lambda applied: [])
    reapply_calls = []
    monkeypatch.setattr(runner.migrate, "reapply_matview_ownership", lambda dsn: reapply_calls.append(dsn))
    log_spy = _LogSpy()
    monkeypatch.setattr(runner, "log", log_spy)

    runner._handle_matview_ownership(["0029_beds_bucket_index"])

    assert reapply_calls == []
    assert log_spy.calls == []


def test_bootstrap_schema_checks_matview_ownership_after_migrating(monkeypatch):
    monkeypatch.setattr(runner.migrate, "run", lambda dsn: ["0021_dedupe_neighborhood_stats"])
    monkeypatch.setattr(runner, "connect", lambda *a, **k: _NullConn())
    monkeypatch.setattr(runner.neighborhoods, "seed", lambda conn: 0)
    matview_calls = []
    monkeypatch.setattr(runner, "_handle_matview_ownership", lambda applied: matview_calls.append(applied))

    runner.bootstrap_schema()

    assert matview_calls == [["0021_dedupe_neighborhood_stats"]]
