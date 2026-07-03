"""Scraper entrypoint (DESIGN §10).

`python -m sfrentals.runner`         → APScheduler loop, every ~2h, max 1 instance.
`python -m sfrentals.runner once`    → run a single cycle now and exit.
`python -m sfrentals.runner migrate` → apply migrations + seed neighborhoods.
`python -m sfrentals.runner backfill-reposts` → group existing active duplicates.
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
            run_cycle()
        except Exception:  # scheduler must survive a failed cycle
            log.exception("cycle_failed")


def bootstrap() -> None:
    """Apply migrations and seed reference neighborhoods (idempotent)."""
    applied = migrate.run()
    log.info("migrated", applied=applied)
    with connect() as conn:
        n = neighborhoods.seed(conn)
    log.info("seeded_neighborhoods", count=n)
    scam_backend.resolve()  # fail loudly at startup on a bad LLM-backend config


def serve() -> None:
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
        bootstrap()
        run_cycle()
    elif cmd == "migrate":
        bootstrap()
    elif cmd == "backfill-reposts":
        with connect() as conn:
            n = persist.backfill_repost_groups(conn)
            conn.commit()
        log.info("backfilled_repost_groups", updated=n)
    elif cmd == "serve":
        bootstrap()
        serve()
    else:
        raise SystemExit(f"unknown command: {cmd}")


if __name__ == "__main__":
    main()
