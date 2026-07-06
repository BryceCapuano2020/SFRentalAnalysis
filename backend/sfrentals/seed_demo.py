"""Seed realistic *synthetic* market data for demo/verification.

Generates ~8 weeks of listings across several neighborhoods (beds 0-3) with
lifecycle/delistings, price history + cuts, reposts, scam rejections and a run
per cycle, then refreshes the matviews — so every chart, trend, WoW, velocity
and scam-rate view shows a meaningful shape.

Every row this module inserts is tagged `is_synthetic = true` (migration
0025) — the schema-level source of truth for what's demo data, checked by the
guards below. The `cl_post_id >= 9_000_000_000` / `[demo]` title prefix
conventions stay too, belt-and-suspenders, but are no longer load-bearing.

Guards against ever mixing synthetic into real data:
  - Refuses outright unless SEED_DEMO_ALLOWED is set (`make seed-demo` sets
    it for you) -- a prod environment that never sets this can't seed by
    accident.
  - Refuses if any REAL listings exist, unless `--force` -- and even then
    never deletes real rows, only ever synthetic ones.
  - Refuses if synthetic listings already exist unless `--wipe` (purge
    synthetic first, then reseed) or `--force` (add more alongside).

    python -m sfrentals.seed_demo [--wipe] [--force]
    python -m sfrentals.seed_demo --purge   # delete only synthetic rows, no reseed
"""
from __future__ import annotations

import argparse
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import structlog

from .config import settings

log = structlog.get_logger(__name__)

WEEKS = 8
DAYS = WEEKS * 7
N_HOODS = 8
SEED = 20260701  # deterministic output for stable verification screenshots

BED_MULT = {0: 0.72, 1: 1.0, 2: 1.42, 3: 1.9}
BED_WEIGHTS = [(0, 0.20), (1, 0.40), (2, 0.28), (3, 0.12)]
DOM_CHOICES = [3, 6, 9, 12, 18, 25, 35, 50, 75, 95]
DOM_WEIGHTS = [10, 13, 12, 10, 9, 7, 5, 4, 2, 1]

MUTABLE = ("price_history", "rejected_listings", "listings", "scrape_runs")
REASON_CODES = ["wire_fraud", "no_showing", "price_too_low", "duplicate_body"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _pick_hoods(conn: psycopg.Connection) -> list[tuple[int, int]]:
    """Return [(hood_id, base_1br_rent)] for the first N seeded neighborhoods."""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM neighborhoods ORDER BY id LIMIT %s", (N_HOODS,))]
    if not ids:
        raise SystemExit("no neighborhoods seeded — run `make migrate` first")
    return [(hid, 2600 + i * 210) for i, hid in enumerate(ids)]


class Seeder:
    def __init__(self, conn: psycopg.Connection):
        self.conn = conn
        self.rng = random.Random(SEED)
        self.pid = 9_000_000_000
        self.now = _now()

    def next_pid(self) -> int:
        self.pid += 1
        return self.pid

    def _price(self, base: float, beds: int, week: int) -> int:
        # upward drift toward recent weeks (drives visible WoW) + modest noise.
        trend = 1 + (WEEKS - week) / WEEKS * 0.12
        noise = 1 + self.rng.uniform(-0.06, 0.06)
        return round(base * BED_MULT[beds] * trend * noise)

    def _insert_listing(self, hid: int, base: float, days_ago: float) -> None:
        beds = self.rng.choices(*zip(*BED_WEIGHTS))[0]
        week = int(days_ago) // 7
        price = self._price(base, beds, week)
        sqft = round((360 + beds * 230) * self.rng.uniform(0.85, 1.2))
        first_seen = self.now - timedelta(days=days_ago)
        dom = self.rng.choices(DOM_CHOICES, DOM_WEIGHTS)[0]
        delisted_at = first_seen + timedelta(days=dom)
        active = delisted_at >= self.now
        pid = self.next_pid()

        self.conn.execute(
            """
            INSERT INTO listings (cl_post_id, subarea, title, url, price, beds,
                baths, sqft, neighborhood_id, first_seen, last_seen, delisted_at,
                posted_at, miss_count, is_synthetic)
            VALUES (%s,'sfc',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,true)
            """,
            (pid, f"[demo] {beds}BR near transit", f"https://sfbay.craigslist.org/sfc/apa/d/{pid}.html",
             price, beds, max(1.0, round(beds * 0.7) or 1.0), sqft, hid,
             first_seen, self.now if active else delisted_at,
             None if active else delisted_at, first_seen),
        )
        # price history: initial observation, plus a cut on ~25% of listings.
        self.conn.execute(
            "INSERT INTO price_history (cl_post_id, price, observed_at, is_synthetic) "
            "VALUES (%s,%s,%s,true)",
            (pid, price, first_seen))
        if self.rng.random() < 0.25 and dom > 6:
            cut_day = first_seen + timedelta(days=self.rng.randint(3, min(dom, 20)))
            cut_price = round(price * (1 - self.rng.uniform(0.03, 0.12)))
            self.conn.execute(
                "INSERT INTO price_history (cl_post_id, price, observed_at, is_synthetic) "
                "VALUES (%s,%s,%s,true)",
                (pid, cut_price, cut_day))
            self.conn.execute(
                "UPDATE listings SET price = %s WHERE cl_post_id = %s", (cut_price, pid))
        # repost: ~12% of delisted listings relist under a shared group id.
        if not active and self.rng.random() < 0.12:
            relist_at = delisted_at + timedelta(days=self.rng.randint(2, 7))
            if relist_at < self.now:
                self._insert_repost(hid, price, beds, sqft, pid, relist_at)

    def _insert_repost(self, hid, price, beds, sqft, orig_pid, relist_at) -> None:
        group = uuid.uuid4()
        self.conn.execute(
            "UPDATE listings SET repost_group_id = %s WHERE cl_post_id = %s",
            (group, orig_pid))
        new_price = round(price * self.rng.uniform(0.92, 1.02))
        pid = self.next_pid()
        dom = self.rng.choice([5, 9, 14])
        delisted_at = relist_at + timedelta(days=dom)
        active = delisted_at >= self.now
        self.conn.execute(
            """
            INSERT INTO listings (cl_post_id, subarea, title, url, price, beds,
                baths, sqft, neighborhood_id, first_seen, last_seen, delisted_at,
                posted_at, repost_group_id, miss_count, is_synthetic)
            VALUES (%s,'sfc',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,true)
            """,
            (pid, f"[demo] {beds}BR (relisted)", f"https://sfbay.craigslist.org/sfc/apa/d/{pid}.html",
             new_price, beds, max(1.0, round(beds * 0.7) or 1.0), sqft, hid,
             relist_at, self.now if active else delisted_at,
             None if active else delisted_at, relist_at, group))
        self.conn.execute(
            "INSERT INTO price_history (cl_post_id, price, observed_at, is_synthetic) "
            "VALUES (%s,%s,%s,true)",
            (pid, new_price, relist_at))

    def _insert_rejections(self, day: datetime, n_rule: int, n_llm: int) -> None:
        for stage, n in (("rule", n_rule), ("llm", n_llm)):
            for _ in range(n):
                self.conn.execute(
                    "INSERT INTO rejected_listings (cl_post_id, stage, reason_code, "
                    "rejected_at, is_synthetic) VALUES (%s,%s,%s,%s,true)",
                    (self.next_pid(), stage, self.rng.choice(REASON_CODES), day))

    def _insert_run(self, day: datetime, *, new, delisted, rr, rl, status="ok") -> None:
        self.conn.execute(
            "INSERT INTO scrape_runs (started_at, finished_at, status, pages_fetched, "
            "new_count, delisted_count, rejected_rule, rejected_llm, parse_errors, "
            "is_synthetic) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,true)",
            (day, day + timedelta(minutes=self.rng.randint(2, 6)), status,
             self.rng.randint(4, 8), new, delisted, rr, rl, self.rng.randint(0, 3)))

    def run(self) -> dict:
        hoods = _pick_hoods(self.conn)
        totals = {"listings": 0, "rejected": 0, "runs": 0}
        for d in range(DAYS, -1, -1):
            day = self.now - timedelta(days=d)
            new_today = delisted_today = 0
            for hid, base in hoods:
                for _ in range(self.rng.randint(6, 10)):
                    before = self.pid
                    self._insert_listing(hid, base, d + self.rng.random())
                    made = self.pid - before
                    totals["listings"] += made
                    new_today += made
            # scam rejections — a realistic minority of ingest (~15% of new).
            n_rule = self.rng.randint(2, 5)
            n_llm = self.rng.randint(0, 2)
            self._insert_rejections(day, n_rule, n_llm)
            totals["rejected"] += n_rule + n_llm
            # one run per day; one mid-history "blocked" for realism.
            status = "blocked" if d == 21 else "ok"
            self._insert_run(day, new=new_today, delisted=delisted_today,
                             rr=n_rule, rl=n_llm, status=status)
            totals["runs"] += 1
        self.conn.commit()
        return totals


def _purge_synthetic(conn: psycopg.Connection) -> dict[str, int]:
    """Delete only `is_synthetic = true` rows, real rows untouched. Child-first
    order: price_history FKs to listings (rejected_listings/scrape_runs don't
    reference listings at all, so their order doesn't matter, but this keeps
    one consistent order with MUTABLE)."""
    counts: dict[str, int] = {}
    for table in MUTABLE:
        cur = conn.execute(f"DELETE FROM {table} WHERE is_synthetic")
        counts[table] = cur.rowcount
    conn.commit()
    return counts


def _refresh_matviews() -> None:
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        for mv in ("mv_price_trends", "mv_neighborhood_stats"):
            c.execute(f"REFRESH MATERIALIZED VIEW {mv}")


def _seed_demo_allowed() -> bool:
    return os.environ.get("SEED_DEMO_ALLOWED", "").strip().lower() in ("1", "true", "yes")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Seed synthetic demo data.")
    ap.add_argument("--wipe", action="store_true",
                    help="purge existing synthetic rows first, then seed fresh")
    ap.add_argument("--force", action="store_true",
                    help="seed even if listings (real or synthetic) already exist")
    ap.add_argument("--purge", action="store_true",
                    help="delete only synthetic rows across all seeded tables and exit (no reseed)")
    args = ap.parse_args(argv)

    if not _seed_demo_allowed():
        raise SystemExit(
            "refusing: SEED_DEMO_ALLOWED is not set. Synthetic demo data must never "
            "reach a real/prod database -- run via `make seed-demo` (sets it for this "
            "invocation) or export SEED_DEMO_ALLOWED=1 explicitly if you mean it.")

    with psycopg.connect(settings.database_url) as conn:
        if args.purge:
            counts = _purge_synthetic(conn)
            print(f"purged synthetic rows: {counts}")
            return

        real = conn.execute(
            "SELECT count(*) FROM listings WHERE NOT is_synthetic").fetchone()[0]
        synthetic = conn.execute(
            "SELECT count(*) FROM listings WHERE is_synthetic").fetchone()[0]
        if real and not args.force:
            raise SystemExit(
                f"refusing: {real} REAL listings exist. Seeding synthetic demo data "
                "here would mix synthetic rows into real data. Pass --force to proceed "
                "anyway -- real rows are never touched; synthetic rows stay tagged "
                "is_synthetic=true and are always removable via --purge.")
        if synthetic and not args.wipe and not args.force:
            raise SystemExit(
                f"refusing: {synthetic} synthetic demo listings already exist. "
                "Pass --wipe to replace or --force to add more.")
        if args.wipe:
            _purge_synthetic(conn)
        totals = Seeder(conn).run()
    _refresh_matviews()
    log.info("seeded_demo", **totals)
    print(f"seeded demo data: {totals}")


if __name__ == "__main__":
    main(sys.argv[1:])
