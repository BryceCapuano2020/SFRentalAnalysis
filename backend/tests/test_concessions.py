"""Concession detection: regex true/false positives, SQL↔Python backfill parity,
and the filter + stats endpoints (DB tests auto-skip if the compose db is down)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sfrentals import concessions
from sfrentals.api.app import app

client = TestClient(app)

MIGRATION = (Path(__file__).parents[1] / "sfrentals" / "migrations"
             / "0003_concessions.sql").read_text()

# Pulls each ('label', 'pattern') tuple out of the migration's VALUES list.
_SQL_VALUES_RE = re.compile(r"\('(\w+)',\s*'([^']*)'\)")

# (text, expected labels) — drives both unit and parity tests. Dozens of cases
# per label: positives plus adjacent false-positive/boundary negatives (partial
# words, reversed word order, plurals) that a looser regex would wrongly match.
SAMPLES: list[tuple[str, list[str]]] = [
    # month_free
    ("First month free!", ["month_free"]),
    ("Two months free with a 12mo lease", ["month_free"]),
    ("Free rent for the first 30 days", ["month_free"]),
    ("One month free with a signed lease", ["month_free"]),
    ("3 months free on select units", ["month_free"]),
    ("Ask about free rent specials", ["month_free"]),
    ("MONTH FREE ON 13-MONTH LEASE", ["month_free"]),
    ("Freedom Tower views from every window", []),
    ("Smoke free building, no pets", []),
    ("Free parking included in rent", []),
    ("This unit is odor free, freshly painted", []),
    ("Six month lease, no free perks included", []),
    # no_deposit
    ("No deposit required, move in today", ["no_deposit"]),
    ("No security deposit for qualified renters", ["no_deposit"]),
    ("no deposit needed with good credit", ["no_deposit"]),
    ("NO DEPOSIT — approved applicants only", ["no_deposit"]),
    ("No security deposit, no application fee", ["no_deposit"]),
    ("Deposit required, no discounts available", []),
    ("One month deposit, no pets allowed", []),
    ("Deposit is non-negotiable, sorry", []),
    ("Security deposit due at signing, no exceptions", []),
    # reduced_deposit
    ("Reduced deposit for good credit", ["reduced_deposit"]),
    ("Ask about our deposit special", ["reduced_deposit"]),
    ("Half deposit special this month", ["reduced_deposit"]),
    ("Low deposit options available", ["reduced_deposit"]),
    ("Deposit special ends soon", ["reduced_deposit"]),
    ("LOW DEPOSIT AVAILABLE NOW", ["reduced_deposit"]),
    ("Deposit reduced by $200 for early signing", []),
    ("Special deposit terms apply", []),
    ("Lowered deposit for good credit this week", []),
    # move_in_special
    ("Move-in special this weekend", ["move_in_special"]),
    ("Move in special — call now", ["move_in_special"]),
    ("movein special available today", ["move_in_special"]),
    ("MOVE-IN SPECIAL: $99 deposit", ["move_in_special"]),
    ("Great move in special going on now", ["move_in_special"]),
    ("Moving in next week, ask about specials", []),
    ("Special financing available, move in today", []),
    # dollars_off
    ("$500 off your first month", ["dollars_off"]),
    ("$1,000 off + no deposit!", ["dollars_off", "no_deposit"]),
    ("$250 off move-in costs", ["dollars_off"]),
    ("$99 off first month rent", ["dollars_off"]),
    ("Take $2,500 off with 13-month lease", ["dollars_off"]),
    ("Off Market listing, $500 credit available", []),
    ("$500,000 property, no discounts off market rent", []),
    ("Save $200 monthly on utilities", []),
    # multi-label + plain negatives
    ("1 month free and move-in special", ["month_free", "move_in_special"]),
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


def test_sql_patterns_are_exact_translation_of_python():
    """0003_concessions.sql's regexes must equal concessions.to_sql_pattern applied
    to concessions._PATTERNS byte-for-byte. Pins string-level parity (not just
    matching behavior) so an edit to one without the other fails immediately,
    regardless of whether the sample corpus happens to exercise the diff."""
    sql_patterns = dict(_SQL_VALUES_RE.findall(MIGRATION))
    assert set(sql_patterns) == set(concessions.LABELS)
    for label in concessions.LABELS:
        assert sql_patterns[label] == concessions.to_sql_pattern(concessions._PATTERNS[label]), label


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

def _ins(db, pid, hood, *, title="Listing", body=None, concessions=None,
         delisted=False, repost_group=None):
    db.execute(
        "INSERT INTO listings (cl_post_id, subarea, title, body, url, "
        "neighborhood_id, concessions, delisted_at, repost_group_id) "
        "VALUES (%s, 'sfc', %s, %s, %s, %s, %s, %s, %s)",
        (pid, title, body, f"https://cl/{pid}", hood, concessions or [],
         datetime.now(timezone.utc) if delisted else None, repost_group),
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


@pytest.mark.db
def test_concession_stats_collapses_repost_group_to_one_unit(db):
    """A farm reposting one concession'd unit 3x must count as ONE
    with-concession unit, not 3 — matching every other rate/median in this
    file (comps.dedupe_units_sql)."""
    import uuid
    h = db.execute("SELECT id FROM neighborhoods ORDER BY id LIMIT 1").fetchone()[0]
    g = uuid.uuid4()
    for i in range(3):
        _ins(db, 10 + i, h, concessions=["month_free"], repost_group=g)
    _ins(db, 20, h, concessions=[])          # distinct, ungrouped unit, no concession
    db.commit()

    r = client.get("/api/stats/concessions").json()
    assert r["total"] == 2 and r["with_concession"] == 1   # not 4 / 3
    assert r["overall_rate"] == 0.5
