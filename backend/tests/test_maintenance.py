"""Retention-tool tests (REVIEW.md P2): archive delisted listings older than a
threshold out of the hot tables. Real data is only days old today, so these
rows are synthetic (backdated `delisted_at`) — proving the tool is a correct
no-op now and works once rows actually age out. Requires the compose `db`
service."""
from __future__ import annotations

import pytest

from sfrentals import maintenance, persist
from sfrentals.geo import neighborhoods
from sfrentals.models import ParsedListing, Verdict

pytestmark = pytest.mark.db


def mk(pid: int) -> ParsedListing:
    return ParsedListing(cl_post_id=pid, subarea="sfc", url=f"u/{pid}", title="Sunny 1BR",
                         body="hardwood floors quiet street", price=3000, beds=1,
                         baths=1.0, sqft=650, lat=37.7749, lng=-122.4194, image_count=4)


def _persist(db, pid: int) -> None:
    listing = mk(pid)
    hood = neighborhoods.resolve(db, listing.lat, listing.lng)
    persist.upsert_listing(db, listing, hood, None, None)


def _backdate_delist(db, pid: int, days_ago: int) -> None:
    db.execute(
        "UPDATE listings SET delisted_at = now() - %s * interval '1 day' WHERE cl_post_id = %s",
        (days_ago, pid),
    )


def test_count_old_delisted_ignores_recent(db):
    _persist(db, 1)
    _backdate_delist(db, 1, 400)  # old
    _persist(db, 2)
    _backdate_delist(db, 2, 10)  # recent
    assert maintenance.count_old_delisted(db, days=365) == 1


def test_dry_run_counts_but_moves_nothing(db):
    _persist(db, 1)
    _backdate_delist(db, 1, 400)
    assert maintenance.archive_old_delisted(db, days=365, dry_run=True) == 1
    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM listings_archive").fetchone()[0] == 0


def test_apply_moves_old_listing_and_history_leaves_recent(db):
    _persist(db, 1)  # old: will be archived
    _backdate_delist(db, 1, 400)
    db.execute("INSERT INTO price_history (cl_post_id, price) VALUES (%s, %s)", (1, 2900))
    _persist(db, 2)  # recent: stays in the hot tables
    _backdate_delist(db, 2, 10)

    moved = maintenance.archive_old_delisted(db, days=365, dry_run=False)
    assert moved == 1

    assert [r[0] for r in db.execute("SELECT cl_post_id FROM listings").fetchall()] == [2]
    assert db.execute("SELECT cl_post_id FROM listings_archive").fetchone() == (1,)
    assert db.execute(
        "SELECT count(*) FROM price_history WHERE cl_post_id = 1"
    ).fetchone()[0] == 0
    assert db.execute(
        "SELECT count(*) FROM price_history_archive WHERE cl_post_id = 1"
    ).fetchone()[0] == 2  # upsert's initial row + the explicit insert above
    assert db.execute(
        "SELECT count(*) FROM price_history WHERE cl_post_id = 2"
    ).fetchone()[0] == 1


def test_apply_drops_body_in_archive_but_keeps_recent_and_active_bodies(db):
    _persist(db, 1)  # old delisted: archived, body must be dropped
    _backdate_delist(db, 1, 400)
    _persist(db, 2)  # recent delisted: stays hot, body untouched
    _backdate_delist(db, 2, 10)
    _persist(db, 3)  # active: never delisted, body untouched
    body_before = mk(1).body

    assert maintenance.archive_old_delisted(db, days=365, dry_run=False) == 1

    assert db.execute(
        "SELECT body FROM listings_archive WHERE cl_post_id = 1"
    ).fetchone() == (None,)
    # Source row is deleted outright, not left with a raw body anywhere.
    assert db.execute(
        "SELECT count(*) FROM listings WHERE cl_post_id = 1"
    ).fetchone()[0] == 0
    assert db.execute(
        "SELECT body FROM listings WHERE cl_post_id = 2"
    ).fetchone() == (body_before,)
    assert db.execute(
        "SELECT body FROM listings WHERE cl_post_id = 3"
    ).fetchone() == (body_before,)


# --- quarantine purge (DESIGN §6 bounded reversal) --------------------------

def _quarantine(db, pid: int, days_ago: int, reason: str = "implausible_price") -> None:
    persist.record_rejected(db, pid, Verdict("reject", "rule", reason))
    persist.quarantine_listings(db, {pid: reason})
    db.execute(
        "UPDATE listings SET hidden_at = now() - %s * interval '1 day' "
        "WHERE cl_post_id = %s", (days_ago, pid),
    )


def test_purge_expired_quarantine_deletes_row_and_history_keeps_ledger(db):
    _persist(db, 1)
    db.execute("INSERT INTO price_history (cl_post_id, price) VALUES (%s, %s)", (1, 2900))
    _quarantine(db, 1, days_ago=40)

    assert maintenance.purge_expired_quarantine(db, days=30) == 1
    assert db.execute("SELECT count(*) FROM listings WHERE cl_post_id=1").fetchone()[0] == 0
    assert db.execute(
        "SELECT count(*) FROM price_history WHERE cl_post_id=1"
    ).fetchone()[0] == 0
    # Content-free ledger row is the one thing that survives, permanently.
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("rule", "implausible_price")


def test_purge_expired_quarantine_leaves_recent_row(db):
    _persist(db, 1)
    _quarantine(db, 1, days_ago=5)  # under the 30d TTL
    assert maintenance.purge_expired_quarantine(db, days=30) == 0
    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 1


def test_purge_expired_quarantine_leaves_non_quarantine_hidden_rows(db):
    _persist(db, 1)
    db.execute(
        "UPDATE listings SET hidden_at = now() - interval '40 days', "
        "hidden_reason = 'cl_flagged' WHERE cl_post_id = 1"
    )
    assert maintenance.purge_expired_quarantine(db, days=30) == 0
    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 1


def test_archive_old_delisted_skips_quarantine_rows(db):
    # Belt-and-suspenders: even if a quarantine row somehow got delisted (edge
    # case -- ordinarily hidden_at is set, not delisted_at), the archive tool
    # must never sweep it in. The purge, not this tool, owns quarantine rows.
    _persist(db, 1)
    _backdate_delist(db, 1, 400)
    db.execute(
        "UPDATE listings SET hidden_reason = 'quarantine:implausible_price' "
        "WHERE cl_post_id = 1"
    )
    assert maintenance.count_old_delisted(db, days=365) == 0
    assert maintenance.archive_old_delisted(db, days=365, dry_run=False) == 0
    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 1
