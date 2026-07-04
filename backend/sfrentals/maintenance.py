"""Data-retention maintenance tool (REVIEW.md P2): archive delisted listings
older than a threshold out of the hot tables, into `*_archive` (migration
0015). NOT wired into the scrape cycle — run manually or via cron:

    python -m sfrentals.maintenance --days 365          # dry-run: count only
    python -m sfrentals.maintenance --days 365 --apply   # move the rows

Archives, never hard-deletes: a listing's detail page is the surviving record
once it's gone from Craigslist, so retired rows move to `listings_archive` /
`price_history_archive` rather than being dropped.
"""
from __future__ import annotations

import argparse

import psycopg
import structlog

from .db import connect

log = structlog.get_logger(__name__)

DEFAULT_RETENTION_DAYS = 365

_OLD_DELISTED = "delisted_at < now() - %s * interval '1 day'"


def count_old_delisted(conn: psycopg.Connection, days: int = DEFAULT_RETENTION_DAYS) -> int:
    """Count hot-table listings delisted more than `days` ago — archival
    candidates for `archive_old_delisted`."""
    return conn.execute(
        f"SELECT count(*) FROM listings WHERE {_OLD_DELISTED}", (days,)
    ).fetchone()[0]


def archive_old_delisted(conn: psycopg.Connection, days: int = DEFAULT_RETENTION_DAYS,
                         dry_run: bool = True) -> int:
    """Move listings delisted more than `days` ago, and their price_history,
    from the hot tables into the archive tables. INSERT...SELECT then DELETE,
    child (price_history) before parent (listings) to respect the FK — all as
    plain statements in the caller's open transaction, so a mid-run failure
    can't split a row across hot and archive.

    ``dry_run`` (default True) only counts; pass False to actually move rows.
    Returns the count moved (or, dry-run, the count that would be)."""
    count = count_old_delisted(conn, days)
    if dry_run or count == 0:
        return count
    conn.execute(
        "INSERT INTO price_history_archive "
        "SELECT ph.* FROM price_history ph JOIN listings l USING (cl_post_id) "
        f"WHERE l.{_OLD_DELISTED}", (days,),
    )
    conn.execute(
        f"INSERT INTO listings_archive SELECT * FROM listings WHERE {_OLD_DELISTED}", (days,)
    )
    conn.execute(
        "DELETE FROM price_history WHERE cl_post_id IN "
        f"(SELECT cl_post_id FROM listings WHERE {_OLD_DELISTED})", (days,),
    )
    conn.execute(f"DELETE FROM listings WHERE {_OLD_DELISTED}", (days,))
    log.info("archived_old_delisted", count=count, days=days)
    return count


def _main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m sfrentals.maintenance",
        description="Archive listings delisted more than --days ago (dry-run by default).",
    )
    parser.add_argument("--days", type=int, default=DEFAULT_RETENTION_DAYS,
                        help=f"age threshold in days (default: {DEFAULT_RETENTION_DAYS})")
    parser.add_argument("--apply", action="store_true",
                        help="actually move rows (default: dry-run, count only)")
    args = parser.parse_args(argv)

    with connect() as conn:
        moved = archive_old_delisted(conn, days=args.days, dry_run=not args.apply)

    if args.apply:
        print(f"archived {moved} listing(s) delisted more than {args.days}d ago")
    else:
        print(f"[dry-run] {moved} listing(s) delisted more than {args.days}d ago "
             f"would be archived (pass --apply to archive)")


if __name__ == "__main__":
    _main()
