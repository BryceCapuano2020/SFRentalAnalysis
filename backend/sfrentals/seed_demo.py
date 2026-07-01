"""Seed realistic *synthetic* market data for demo/verification.

Generates ~8 weeks of listings across several neighborhoods (beds 0-3) with
lifecycle/delistings, price history + cuts, reposts, scam rejections and a run
per cycle, then refreshes the matviews — so every chart, trend, WoW, velocity
and scam-rate view shows a meaningful shape.

Clearly synthetic and never silently mixed with real scrapes: refuses to run
when listings already exist unless `--force`; `--wipe` truncates first.

    python -m sfrentals.seed_demo [--wipe] [--force]
"""
from __future__ import annotations

import argparse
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
                posted_at, miss_count)
            VALUES (%s,'sfc',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0)
            """,
            (pid, f"[demo] {beds}BR near transit", f"https://sfbay.craigslist.org/sfc/apa/d/{pid}.html",
             price, beds, max(1.0, round(beds * 0.7) or 1.0), sqft, hid,
             first_seen, self.now if active else delisted_at,
             None if active else delisted_at, first_seen),
        )
        # price history: initial observation, plus a cut on ~25% of listings.
        self.conn.execute(
            "INSERT INTO price_history (cl_post_id, price, observed_at) VALUES (%s,%s,%s)",
            (pid, price, first_seen))
        if self.rng.random() < 0.25 and dom > 6:
            cut_day = first_seen + timedelta(days=self.rng.randint(3, min(dom, 20)))
            cut_price = round(price * (1 - self.rng.uniform(0.03, 0.12)))
            self.conn.execute(
                "INSERT INTO price_history (cl_post_id, price, observed_at) VALUES (%s,%s,%s)",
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
                posted_at, repost_group_id, miss_count)
            VALUES (%s,'sfc',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0)
            """,
            (pid, f"[demo] {beds}BR (relisted)", f"https://sfbay.craigslist.org/sfc/apa/d/{pid}.html",
             new_price, beds, max(1.0, round(beds * 0.7) or 1.0), sqft, hid,
             relist_at, self.now if active else delisted_at,
             None if active else delisted_at, relist_at, group))
        self.conn.execute(
            "INSERT INTO price_history (cl_post_id, price, observed_at) VALUES (%s,%s,%s)",
            (pid, new_price, relist_at))

    def _insert_rejections(self, day: datetime, n_rule: int, n_llm: int) -> None:
        for stage, n in (("rule", n_rule), ("llm", n_llm)):
            for _ in range(n):
                self.conn.execute(
                    "INSERT INTO rejected_listings (cl_post_id, stage, reason_code, "
                    "rejected_at) VALUES (%s,%s,%s,%s)",
                    (self.next_pid(), stage, self.rng.choice(REASON_CODES), day))

    def _insert_run(self, day: datetime, *, new, delisted, rr, rl, status="ok") -> None:
        self.conn.execute(
            "INSERT INTO scrape_runs (started_at, finished_at, status, pages_fetched, "
            "new_count, delisted_count, rejected_rule, rejected_llm, parse_errors) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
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


def _wipe(conn: psycopg.Connection) -> None:
    conn.execute(f"TRUNCATE {', '.join(MUTABLE)} RESTART IDENTITY CASCADE")
    conn.commit()


def _refresh_matviews() -> None:
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        for mv in ("mv_price_trends", "mv_neighborhood_stats"):
            c.execute(f"REFRESH MATERIALIZED VIEW {mv}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Seed synthetic demo data.")
    ap.add_argument("--wipe", action="store_true",
                    help="truncate listings/history/rejections/runs first")
    ap.add_argument("--force", action="store_true",
                    help="seed even if listings already exist")
    args = ap.parse_args(argv)

    with psycopg.connect(settings.database_url) as conn:
        existing = conn.execute("SELECT count(*) FROM listings").fetchone()[0]
        if existing and not args.wipe and not args.force:
            raise SystemExit(
                f"refusing: {existing} listings already exist. "
                "Pass --wipe to replace or --force to add demo data anyway.")
        if args.wipe:
            _wipe(conn)
        totals = Seeder(conn).run()
    _refresh_matviews()
    log.info("seeded_demo", **totals)
    print(f"seeded demo data: {totals}")


if __name__ == "__main__":
    main(sys.argv[1:])
