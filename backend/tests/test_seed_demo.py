"""Synthetic-marker + purge + guard tests (migration 0025_synthetic_marker):
seed_demo's ONLY safeguard used to be the informal cl_post_id >= 9e9 / "[demo]"
title convention -- one `--force` away from silently mixing synthetic rows
into real data with no clean way to identify or purge them. `is_synthetic` is
now the schema-level source of truth these tests exercise. Requires the
compose `db` service."""
from __future__ import annotations

import pytest

from sfrentals import persist
from sfrentals.geo import neighborhoods
from sfrentals.models import ParsedListing
from sfrentals.seed_demo import Seeder, _purge_synthetic, main

pytestmark = pytest.mark.db

SEEDED_TABLES = ("price_history", "rejected_listings", "listings", "scrape_runs")


def _real_listing(db, pid: int) -> None:
    """Insert a real (is_synthetic defaults false) listing via the normal
    ingest path -- same helper pattern as test_maintenance.py."""
    listing = ParsedListing(cl_post_id=pid, subarea="sfc", url=f"u/{pid}", title="Sunny 1BR",
                            body="hardwood floors quiet street", price=3000, beds=1,
                            baths=1.0, sqft=650, lat=37.7749, lng=-122.4194, image_count=4)
    hood = neighborhoods.resolve(db, listing.lat, listing.lng)
    persist.upsert_listing(db, listing, hood, None, None)
    db.commit()


def _synthetic_listing(db, pid: int) -> None:
    """Insert a minimal is_synthetic=true row directly -- mirrors seed_demo's
    own INSERT shape without paying for a full 8-week Seeder().run()."""
    db.execute(
        "INSERT INTO listings (cl_post_id, subarea, title, url, price, beds, "
        "is_synthetic) VALUES (%s,'sfc','[demo] 1BR','u/%s',3000,1,true)",
        (pid, pid),
    )
    db.commit()


def test_seeder_marks_every_row_synthetic(db):
    Seeder(db).run()
    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] > 0
    for table in SEEDED_TABLES:
        real = db.execute(f"SELECT count(*) FROM {table} WHERE NOT is_synthetic").fetchone()[0]
        synthetic = db.execute(f"SELECT count(*) FROM {table} WHERE is_synthetic").fetchone()[0]
        assert real == 0, f"{table} has a non-synthetic row after Seeder().run()"
        assert synthetic > 0, f"{table} got no rows from Seeder().run()"


def test_purge_removes_only_synthetic_rows(db):
    _real_listing(db, 1)
    _synthetic_listing(db, 9_000_000_001)
    db.execute(
        "INSERT INTO price_history (cl_post_id, price, is_synthetic) VALUES (%s,%s,true)",
        (9_000_000_001, 3000),
    )
    db.execute(
        "INSERT INTO rejected_listings (cl_post_id, stage, reason_code, is_synthetic) "
        "VALUES (%s,'rule','wire_fraud',true)",
        (9_000_000_002,),
    )
    db.execute(
        "INSERT INTO scrape_runs (started_at, finished_at, status, is_synthetic) "
        "VALUES (now(), now(), 'ok', true)"
    )
    db.commit()

    counts = _purge_synthetic(db)

    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 1
    assert db.execute("SELECT cl_post_id FROM listings").fetchone()[0] == 1
    for table in SEEDED_TABLES:
        assert db.execute(f"SELECT count(*) FROM {table} WHERE is_synthetic").fetchone()[0] == 0
        assert counts[table] > 0


def test_guard_refuses_seed_over_real_data(db, monkeypatch):
    monkeypatch.setenv("SEED_DEMO_ALLOWED", "1")
    _real_listing(db, 1)

    with pytest.raises(SystemExit, match="REAL listings exist"):
        main([])

    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM listings WHERE is_synthetic").fetchone()[0] == 0


def test_guard_force_seeds_alongside_real_without_touching_it(db, monkeypatch):
    monkeypatch.setenv("SEED_DEMO_ALLOWED", "1")
    _real_listing(db, 1)

    main(["--force"])

    assert db.execute(
        "SELECT count(*) FROM listings WHERE NOT is_synthetic"
    ).fetchone()[0] == 1
    assert db.execute(
        "SELECT count(*) FROM listings WHERE is_synthetic"
    ).fetchone()[0] > 0


def test_guard_refuses_reseed_over_existing_synthetic_without_wipe_or_force(db, monkeypatch):
    monkeypatch.setenv("SEED_DEMO_ALLOWED", "1")
    _synthetic_listing(db, 9_000_000_001)

    with pytest.raises(SystemExit, match="synthetic demo listings already exist"):
        main([])


def test_guard_refuses_without_seed_demo_allowed_env(db, monkeypatch):
    monkeypatch.delenv("SEED_DEMO_ALLOWED", raising=False)

    with pytest.raises(SystemExit, match="SEED_DEMO_ALLOWED"):
        main([])

    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 0


def test_purge_flag_deletes_synthetic_and_exits_without_reseeding(db, monkeypatch):
    monkeypatch.setenv("SEED_DEMO_ALLOWED", "1")
    _real_listing(db, 1)
    _synthetic_listing(db, 9_000_000_001)

    main(["--purge"])

    assert db.execute("SELECT count(*) FROM listings").fetchone()[0] == 1
    assert db.execute("SELECT cl_post_id FROM listings").fetchone()[0] == 1
