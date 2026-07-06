"""Scraper entrypoint (DESIGN §10).

`python -m sfrentals.runner`         → APScheduler loop, every ~2h, max 1 instance.
`python -m sfrentals.runner once`    → run a single cycle now and exit (schema
                                        assumed already migrated).
`python -m sfrentals.runner migrate` → apply migrations + seed neighborhoods,
                                        then exit. One-shot DDL step: run this
                                        as a separate deploy step (or under a
                                        privileged DB role) ahead of `once`/
                                        `serve`, which never run DDL themselves.
`python -m sfrentals.runner backfill-reposts` → group existing active duplicates.

`serve` still runs schema bootstrap once at startup for dev convenience (a
fresh checkout self-migrates), but every scheduled cycle after that — and every
`once` invocation — skips it, so the per-cycle path can run under a
least-privilege writer role with no DDL grants.

DSN-per-role (deploy/db/roles.sql): `migrate`/bootstrap uses
`DATABASE_URL_MIGRATE` (sfr_migrate, DDL owner); `once`/scheduled cycles use
`DATABASE_URL_WRITER` (sfr_writer, scrape-table writes + matview refresh).
Each falls back to `DATABASE_URL` when unset, so a single-DSN dev/test setup
keeps working unchanged.
"""
from __future__ import annotations

import sys
import uuid

import structlog
from apscheduler.schedulers.blocking import BlockingScheduler

from . import migrate, persist
from .config import settings
from .db import connect
from .geo import neighborhoods
from .logging import configure
from .scam import backend as scam_backend
from .scraper.pipeline import run_cycle

log = structlog.get_logger(__name__)


def _cycle() -> None:
    with structlog.contextvars.bound_contextvars(run=str(uuid.uuid4())):
        try:
            run_cycle(dsn=settings.database_url_writer)
        except Exception:  # scheduler must survive a failed cycle
            log.exception("cycle_failed")


def bootstrap_schema() -> None:
    """Apply migrations and seed reference neighborhoods (idempotent DDL).

    Needs DDL privileges, so it's split out of the per-cycle path: run it as a
    one-shot step (the `migrate` subcommand, or once at `serve` startup for dev
    convenience) — never on every `once`/scheduled cycle. Runs as sfr_migrate
    (settings.database_url_migrate); the per-cycle path below runs as
    sfr_writer, which has no DDL grants.
    """
    applied = migrate.run(settings.database_url_migrate)
    log.info("migrated", applied=applied)
    with connect(settings.database_url_migrate) as conn:
        n = neighborhoods.seed(conn)
    log.info("seeded_neighborhoods", count=n)


def _check_backend() -> None:
    """Resolve the configured LLM backend now, so a bad config crashes loudly
    up front rather than fail-opening silently inside a scheduled cycle's
    swallowed exception. Not DDL — safe to run on every `once`/cycle start."""
    scam_backend.resolve()


def serve() -> None:
    _check_backend()
    sched = BlockingScheduler(timezone="UTC")
    sched.add_job(
        _cycle, "interval", hours=settings.scrape_interval_hours,
        max_instances=1, coalesce=True, next_run_time=None,
    )
    log.info("scheduler_start", interval_hours=settings.scrape_interval_hours)
    _cycle()  # run once on startup, then on the interval
    sched.start()


def main(argv: list[str] | None = None) -> None:
    configure()
    argv = argv if argv is not None else sys.argv[1:]
    cmd = argv[0] if argv else "serve"
    if cmd == "once":
        _check_backend()
        run_cycle(dsn=settings.database_url_writer)
    elif cmd == "migrate":
        bootstrap_schema()
    elif cmd == "backfill-reposts":
        with connect(settings.database_url_writer) as conn:
            n = persist.backfill_repost_groups(conn)
            conn.commit()
        log.info("backfilled_repost_groups", updated=n)
    elif cmd == "serve":
        bootstrap_schema()  # dev convenience: fresh `serve` self-migrates once
        serve()
    else:
        raise SystemExit(f"unknown command: {cmd}")


if __name__ == "__main__":
    main()
