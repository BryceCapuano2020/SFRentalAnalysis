"""Retention-tool tests (REVIEW.md P2): archive delisted listings older than a
threshold out of the hot tables. Real data is only days old today, so these
rows are synthetic (backdated `delisted_at`) — proving the tool is a correct
no-op now and works once rows actually age out. Requires the compose `db`
service."""
from __future__ import annotations

import pytest

from sfrentals import maintenance, persist
from sfrentals.geo import neighborhoods
from sfrentals.models import ParsedListing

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
