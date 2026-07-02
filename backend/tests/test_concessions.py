"""Concession detection: regex true/false positives, SQL↔Python backfill parity,
and the filter + stats endpoints (DB tests auto-skip if the compose db is down)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sfrentals import concessions
from sfrentals.api.app import app

client = TestClient(app)

MIGRATION = (Path(__file__).parents[1] / "sfrentals" / "migrations"
             / "0003_concessions.sql").read_text()

# (text, expected labels) — drives both unit and parity tests.
SAMPLES: list[tuple[str, list[str]]] = [
    ("First month free!", ["month_free"]),
    ("Two months free with a 12mo lease", ["month_free"]),
    ("Free rent for the first 30 days", ["month_free"]),
    ("No deposit required, move in today", ["no_deposit"]),
    ("No security deposit for qualified renters", ["no_deposit"]),
    ("Reduced deposit for good credit", ["reduced_deposit"]),
    ("Ask about our deposit special", ["reduced_deposit"]),
    ("Move-in special this weekend", ["move_in_special"]),
    ("Move in special — call now", ["move_in_special"]),
    ("$500 off your first month", ["dollars_off"]),
    ("$1,000 off + no deposit!", ["dollars_off", "no_deposit"]),
    ("1 month free and move-in special", ["month_free", "move_in_special"]),
    # False positives — concession context absent.
    ("Smoke free building, no pets", []),
    ("Free parking included in rent", []),
    ("Bright 1BR near transit", []),
    ("Pet friendly, hardwood floors", []),
]


# --- unit: regex precision -------------------------------------------------

@pytest.mark.parametrize("text,expected", SAMPLES)
def test_detect(text, expected):
    assert concessions.detect(text, None) == sorted(expected)


def test_detect_splits_title_and_body():
    assert concessions.detect("$300 off", "no deposit") == ["dollars_off", "no_deposit"]


def test_detect_empty():
    assert concessions.detect(None, None) == []


# --- DB-backed: migration backfill parity ----------------------------------

@pytest.mark.db
def test_backfill_parity_with_python(db):
    """The migration's SQL regex backfill must agree with Python detect() per row."""
    h = db.execute("SELECT id FROM neighborhoods ORDER BY id LIMIT 1").fetchone()[0]
    for i, (text, _) in enumerate(SAMPLES):
        db.execute(
            "INSERT INTO listings (cl_post_id, subarea, title, body, url, "
            "neighborhood_id) VALUES (%s, 'sfc', %s, %s, %s, %s)",
            (900 + i, text, "call for details", f"https://cl/{900+i}", h),
        )
    db.commit()
    db.execute(MIGRATION)  # idempotent; re-runs ADD COLUMN IF NOT EXISTS + backfill
    db.commit()
    rows = db.execute(
        "SELECT title, concessions FROM listings ORDER BY cl_post_id"
    ).fetchall()
    for title, sql_labels in rows:
        assert sorted(sql_labels) == concessions.detect(title, "call for details"), title


# --- endpoints -------------------------------------------------------------

def _ins(db, pid, hood, *, title="Listing", body=None, concessions=None, delisted=False):
    db.execute(
        "INSERT INTO listings (cl_post_id, subarea, title, body, url, "
        "neighborhood_id, concessions, delisted_at) "
        "VALUES (%s, 'sfc', %s, %s, %s, %s, %s, %s)",
        (pid, title, body, f"https://cl/{pid}", hood, concessions or [],
         datetime.now(timezone.utc) if delisted else None),
    )


@pytest.mark.db
def test_listings_has_concession_filter_and_field(db):
    h = db.execute("SELECT id FROM neighborhoods ORDER BY id LIMIT 1").fetchone()[0]
    _ins(db, 1, h, concessions=["month_free"])
    _ins(db, 2, h, concessions=["no_deposit", "dollars_off"])
    _ins(db, 3, h, concessions=[])
    db.commit()

    allr = client.get("/api/listings").json()
    assert allr["total"] == 3
    by_id = {r["cl_post_id"]: r for r in allr["data"]}
    assert by_id[2]["concessions"] == ["no_deposit", "dollars_off"]
    assert by_id[3]["concessions"] == []

    filtered = client.get("/api/listings", params={"has_concession": "true"}).json()
    assert filtered["total"] == 2
    assert all(r["concessions"] for r in filtered["data"])


@pytest.mark.db
def test_concession_stats_overall_and_per_hood(db):
    h = [r[0] for r in db.execute(
        "SELECT id FROM neighborhoods ORDER BY id LIMIT 2")]
    _ins(db, 1, h[0], concessions=["month_free"])
    _ins(db, 2, h[0], concessions=[])
    _ins(db, 3, h[1], concessions=["no_deposit"])
    _ins(db, 4, h[1], concessions=["dollars_off"])
    _ins(db, 5, h[1], concessions=["month_free"], delisted=True)  # inactive → excluded
    db.commit()

    r = client.get("/api/stats/concessions").json()
    assert r["total"] == 4 and r["with_concession"] == 3
    assert r["overall_rate"] == 0.75
    by_hood = {n["neighborhood_id"]: n for n in r["neighborhoods"]}
    assert (by_hood[h[0]]["total"], by_hood[h[0]]["with_concession"]) == (2, 1)
    assert by_hood[h[0]]["rate"] == 0.5
    assert by_hood[h[1]]["rate"] == 1.0
