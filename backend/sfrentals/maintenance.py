"""Data-retention maintenance tool (REVIEW.md P2): archive delisted listings
older than a threshold out of the hot tables, into `*_archive` (migration
0015). NOT wired into the scrape cycle — run manually or via cron:

    python -m sfrentals.maintenance --days 365          # dry-run: count only
    python -m sfrentals.maintenance --days 365 --apply   # move the rows

Archives, never hard-deletes: a listing's detail page is the surviving record
once it's gone from Craigslist, so retired rows move to `listings_archive` /
`price_history_archive` rather than being dropped. Exception: the raw ad
`body` text is dropped (set NULL) at archive time, not carried over -- it's
only needed while a listing is active/recently-delisted (repost matching,
scam gate, exoneration all query active rows only), and it can carry a
poster's phone/email verbatim, so it isn't retained indefinitely.

``purge_expired_quarantine`` (below) is the one exception to "never hard-
delete": quarantine rows (DESIGN §6) are a deliberately time-bounded audit
copy, not a permanent record, so they're purged outright rather than archived.
That purge IS wired into the scrape cycle (scraper/pipeline.py, every cycle,
cheap bounded DELETE) — it's also exposed here for manual/cron use.
"""
from __future__ import annotations

import argparse

import psycopg
import structlog

from .config import settings
from .db import connect

log = structlog.get_logger(__name__)

DEFAULT_RETENTION_DAYS = 365

# Quarantine rows (hidden_reason 'quarantine:<code>') are excluded here even
# though delisted_at is almost always NULL for them (they're hidden, not
# delisted) -- explicit belt-and-suspenders so this tool can never sweep one
# into the archive tables even if a lifecycle edge case ever delists one.
# hidden_reason IS NULL for ordinary delisted listings, and NULL NOT LIKE
# anything is NULL (falsy) -- must OR in the IS NULL case or it wrongly
# excludes every plain delist too.
_OLD_DELISTED = (
    "delisted_at < now() - %s * interval '1 day' "
    "AND (hidden_reason IS NULL OR hidden_reason NOT LIKE 'quarantine:%%')"
)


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
    # Retention (REVIEW.md P2): raw ad body is only needed while a listing is
    # active or recently delisted -- repost/simhash matching and the gate only
    # query ACTIVE rows (delisted_at IS NULL; see scam_corpus.body_dup_signal,
    # sweep.py), and the review/exoneration window closes long before `days`.
    # A poster's phone/email can be embedded in the body (rules.redact_contact
    # only strips it for the outbound LLM call, never at rest), so once a row
    # is old enough to archive, drop the archive copy's body rather than
    # retain it forever. Separate UPDATE (not folded into the INSERT above) to
    # keep the INSERT...SELECT * column-parity contract intact; source row is
    # removed outright by the DELETE below, so nothing raw survives in either
    # table.
    conn.execute(
        "UPDATE listings_archive SET body = NULL WHERE cl_post_id IN "
        f"(SELECT cl_post_id FROM listings WHERE {_OLD_DELISTED})", (days,),
    )
    conn.execute(
        "DELETE FROM price_history WHERE cl_post_id IN "
        f"(SELECT cl_post_id FROM listings WHERE {_OLD_DELISTED})", (days,),
    )
    conn.execute(f"DELETE FROM listings WHERE {_OLD_DELISTED}", (days,))
    log.info("archived_old_delisted", count=count, days=days)
    return count


_QUARANTINE_EXPIRED = (
    "hidden_reason LIKE 'quarantine:%%' AND hidden_at < now() - %s * interval '1 day'"
)


def purge_expired_quarantine(conn: psycopg.Connection,
                             days: int = settings.quarantine_ttl_days) -> int:
    """Hard-delete rule-stage hard rejects quarantined (DESIGN §6) more than
    `days` ago: child price_history first (FK), then the listings row, as
    plain statements in the caller's open transaction (mirrors
    archive_old_delisted's child-then-parent ordering). The content-free
    `rejected_listings` ledger row (stage='rule') is left untouched — it's the
    permanent audit trail this whole tradeoff is built around. Returns the
    count of listings rows purged."""
    conn.execute(
        "DELETE FROM price_history WHERE cl_post_id IN "
        f"(SELECT cl_post_id FROM listings WHERE {_QUARANTINE_EXPIRED})", (days,),
    )
    cur = conn.execute(f"DELETE FROM listings WHERE {_QUARANTINE_EXPIRED}", (days,))
    if cur.rowcount:
        log.info("purged_expired_quarantine", count=cur.rowcount, days=days)
    return cur.rowcount


def _main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m sfrentals.maintenance",
        description="Archive listings delisted more than --days ago (dry-run by default).",
    )
    parser.add_argument("--days", type=int, default=DEFAULT_RETENTION_DAYS,
                        help=f"age threshold in days (default: {DEFAULT_RETENTION_DAYS})")
    parser.add_argument("--apply", action="store_true",
                        help="actually move rows (default: dry-run, count only)")
    parser.add_argument("--purge-quarantine", action="store_true",
                        help="instead of archiving, hard-delete quarantine rows "
                             "older than --quarantine-days (already runs "
                             "automatically every scrape cycle; manual/cron use)")
    parser.add_argument("--quarantine-days", type=int, default=settings.quarantine_ttl_days,
                        help=f"quarantine age threshold in days "
                             f"(default: {settings.quarantine_ttl_days})")
    args = parser.parse_args(argv)

    # Same writes as the per-cycle path (DELETE/INSERT on listings +
    # price_history) -- runs as sfr_writer, no DDL grants needed.
    if args.purge_quarantine:
        with connect(settings.database_url_writer) as conn:
            purged = purge_expired_quarantine(conn, days=args.quarantine_days)
        print(f"purged {purged} quarantined listing(s) older than {args.quarantine_days}d")
        return

    with connect(settings.database_url_writer) as conn:
        moved = archive_old_delisted(conn, days=args.days, dry_run=not args.apply)

    if args.apply:
        print(f"archived {moved} listing(s) delisted more than {args.days}d ago")
    else:
        print(f"[dry-run] {moved} listing(s) delisted more than {args.days}d ago "
             f"would be archived (pass --apply to archive)")


if __name__ == "__main__":
    _main()
