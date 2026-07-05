"""SQL-first analytics. Percentiles via percentile_cont; the neighborhood
snapshot reads M1's mv_neighborhood_stats matview (refreshed post-scrape), all
other endpoints run direct aggregates over base tables for filter flexibility
and true cross-neighborhood percentiles (correct where a matview grouped by
neighborhood cannot aggregate). Active listing = delisted_at IS NULL."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row

from .. import comps, leverage
from ..config import settings
from ..scam.rules import COMP_MIN_SAMPLE
from ..scraper.amenities import PARKING_HAS

WINDOW_DAYS = {"30d": 30, "90d": 90, "180d": 180, "365d": 365}

# Parking enums (attrs->>'parking') that count as "has parking" for the filter
# and the market stat — SQL literal list, e.g. ('garage','off_street','carport').
_PARKING_HAS_SQL = "(" + ",".join(f"'{v}'" for v in PARKING_HAS) + ")"

# Compact renter-facing amenity view over the attrs jsonb. Presence-flag keys
# mirror what the scraper stores; laundry/parking/housing_type are the
# normalized enums (null when the source listing didn't disclose them).
def _amenities(attrs: dict | None) -> dict:
    a = attrs or {}
    return {
        "pets_cat": "pets_cat" in a,
        "pets_dog": "pets_dog" in a,
        "furnished": "is_furnished" in a,
        "no_smoking": "no_smoking" in a,
        "laundry": a.get("laundry"),
        "parking": a.get("parking"),
        "housing_type": a.get("housing_type"),
    }

# Fair-price gauge: a listing's price vs the median of its active neighborhood x
# beds comps (same basis as persist.comp_median's hood tier, min sample
# COMP_MIN_SAMPLE). value=good surfaces listings priced at/below this discount.
VS_MARKET_GOOD = -0.10

# Rent-histogram axis ceiling (USD/mo). Real SF rents top out well below this;
# matches the stage-1 gate hard-reject bound (scam.rules.GATE_PRICE_MAX).
PRICE_CAP = 50000

# Market start honoring the Craigslist post date: LEAST skips NULLs, so this is
# min(posted_at, first_seen) when posted_at is set, else first_seen. For a repost
# group it's the earliest start across all members (groups.group_start) = true
# time on market; ungrouped rows fall back to their own start. Requires the
# groups LEFT JOIN (aliased g), present on every query that uses _START/_DOM.
_START = "COALESCE(g.group_start, LEAST(l.posted_at, l.first_seen))"
# days-on-market in whole days from the market start to delisted (or now, if active).
_DOM = f"extract(epoch from (coalesce(l.delisted_at, now()) - {_START})) / 86400.0"

# Single source of truth for listing visibility. delisted_at is the liveness
# column (NULL = on-market, non-NULL = archived); referenced by both listings()
# and listings_geo() so "active" has exactly one definition.
ACTIVE_SQL = "l.delisted_at IS NULL"
DELISTED_SQL = "l.delisted_at IS NOT NULL"

# Scam-suspect soft-hide (persist.hide_listings): orthogonal to delisted_at, so
# hidden rows are excluded from BOTH active and delisted/gone surfaces. Applied
# to every base-table read that surfaces or aggregates listings (inline as
# `hidden_at IS NULL`, or `l.hidden_at IS NULL` where the table is aliased).
NOT_HIDDEN_SQL = "l.hidden_at IS NULL"

# Signed % of the latest decrease; NULL for non-cut rows so they sort NULLS LAST.
_CUT_PCT = "CASE WHEN cu.price < cu.prev THEN (cu.price - cu.prev)::float / cu.prev END"

_SORT_COLS = {
    "price": "l.price",
    "beds": "l.beds",
    "sqft": "l.sqft",
    "posted": "l.posted_at",
    "dom": "days_on_market",
    "vs_market": "vs_market",
    "price_cut": _CUT_PCT,
}

# Budget explorer: neighborhoods below this active-listing count are demoted in
# the affordability ranking so a lone 1/1 = 100% hood can't top a well-sampled
# one. They still appear — just after the statistically meaningful markets.
BUDGET_MIN_SAMPLE = 5


def since_of(window: str | None) -> datetime | None:
    """Window param → cutoff timestamp; None (omitted) = all history."""
    if not window:
        return None
    return datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS[window])


# --- stats -----------------------------------------------------------------

def trends(conn: psycopg.Connection, hood: int | None, beds: int | None,
           since: datetime | None) -> dict:
    rows = conn.execute(
        """
        SELECT beds, date_trunc('day', first_seen)::date AS day,
               percentile_cont(0.25) WITHIN GROUP (ORDER BY price) AS p25,
               percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median,
               percentile_cont(0.75) WITHIN GROUP (ORDER BY price) AS p75,
               count(*) AS n
        FROM listings
        WHERE price IS NOT NULL AND beds IS NOT NULL AND hidden_at IS NULL
          AND (%(hood)s::int IS NULL OR neighborhood_id = %(hood)s)
          AND (%(beds)s::int IS NULL OR beds = %(beds)s)
          AND (%(since)s::timestamptz IS NULL OR first_seen >= %(since)s)
        GROUP BY beds, date_trunc('day', first_seen)::date
        ORDER BY beds, day
        """,
        {"hood": hood, "beds": beds, "since": since},
    ).fetchall()
    series: dict[int, list[dict]] = {}
    for b, day, p25, median, p75, n in rows:
        series.setdefault(b, []).append(
            {"day": day, "p25": round(p25), "median": round(median),
             "p75": round(p75), "n": n}
        )
    return {"series": [{"beds": b, "points": pts} for b, pts in sorted(series.items())]}


# A median (and its WoW delta) from fewer than this many active listings is
# noise, not a neighborhood statistic — mirrors the comps sample-honesty
# discipline (COMP_MIN_SAMPLE) applied here to the neighborhood snapshot.
NEIGHBORHOOD_MIN_SAMPLE = 3


def neighborhood_stats(conn: psycopg.Connection) -> list[dict]:
    rows = conn.execute(
        """
        WITH wow AS (
          SELECT neighborhood_id,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY price)
              FILTER (WHERE first_seen >= now() - interval '7 days') AS this_week,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY price)
              FILTER (WHERE first_seen >= now() - interval '14 days'
                      AND first_seen < now() - interval '7 days') AS last_week
          FROM listings
          WHERE price IS NOT NULL AND neighborhood_id IS NOT NULL
            AND hidden_at IS NULL
          GROUP BY neighborhood_id
        )
        SELECT n.id, n.name,
               round(s.median_rent)::int AS median_rent,
               round(s.median_ppsf::numeric, 2)::float AS median_ppsf,
               s.inventory,
               CASE WHEN w.last_week > 0
                 THEN round(((w.this_week - w.last_week) / w.last_week)::numeric, 4)::float
               END AS wow_change
        FROM mv_neighborhood_stats s
        JOIN neighborhoods n ON n.id = s.neighborhood_id
        LEFT JOIN wow w ON w.neighborhood_id = s.neighborhood_id
        ORDER BY n.name
        """
    ).fetchall()
    return [
        {"neighborhood_id": nid, "name": name,
         "median_rent": mr if inv >= NEIGHBORHOOD_MIN_SAMPLE else None,
         "median_ppsf": pp if inv >= NEIGHBORHOOD_MIN_SAMPLE else None,
         "inventory": inv,
         "wow_change": wow if inv >= NEIGHBORHOOD_MIN_SAMPLE else None}
        for nid, name, mr, pp, inv, wow in rows
    ]


def velocity(conn: psycopg.Connection, hood: int | None, beds: int | None,
             since: datetime | None) -> dict:
    row = conn.execute(
        f"""
        WITH groups AS (
          SELECT repost_group_id, min(LEAST(posted_at, first_seen)) AS group_start
          FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL
          GROUP BY 1
        ),
        d AS (
          SELECT extract(epoch from (l.delisted_at - {_START})) / 86400.0 AS dom
          FROM listings l LEFT JOIN groups g ON g.repost_group_id = l.repost_group_id
          WHERE l.delisted_at IS NOT NULL AND l.hidden_at IS NULL
            AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
            AND (%(beds)s::int IS NULL OR l.beds = %(beds)s)
            AND (%(since)s::timestamptz IS NULL OR l.delisted_at >= %(since)s)
        )
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY dom) AS median_dom,
               count(*) AS n,
               count(*) FILTER (WHERE dom <= 7),
               count(*) FILTER (WHERE dom > 7  AND dom <= 14),
               count(*) FILTER (WHERE dom > 14 AND dom <= 30),
               count(*) FILTER (WHERE dom > 30 AND dom <= 60),
               count(*) FILTER (WHERE dom > 60 AND dom <= 90),
               count(*) FILTER (WHERE dom > 90)
        FROM d
        """,
        {"hood": hood, "beds": beds, "since": since},
    ).fetchone()
    labels = ["0-7d", "8-14d", "15-30d", "31-60d", "61-90d", "90d+"]
    median = round(row[0]) if row[0] is not None else None
    distribution = [{"label": lb, "count": c} for lb, c in zip(labels, row[2:])]
    return {"median_dom": median, "n": row[1], "distribution": distribution}


_DIST_SCOPE = """
    SELECT price FROM listings
    WHERE price IS NOT NULL AND hidden_at IS NULL
      AND (%(hood)s::int IS NULL OR neighborhood_id = %(hood)s)
      AND (%(beds)s::int IS NULL OR beds = %(beds)s)
      AND (%(since)s::timestamptz IS NULL OR first_seen >= %(since)s)
"""


def distribution(conn: psycopg.Connection, hood: int | None, beds: int | None,
                 since: datetime | None, n_buckets: int = 12) -> dict:
    p = {"hood": hood, "beds": beds, "since": since}
    n, lo, hi = conn.execute(
        f"SELECT count(*), min(price), least(max(price), {PRICE_CAP}) "
        f"FROM ({_DIST_SCOPE}) s",
        p,
    ).fetchone()
    if not n:
        return {"buckets": [], "n": 0}
    # Clamp the top of the range to a plausible rent ceiling so a lone typo'd
    # or miscategorized price (e.g. a $1.5M for-sale post) that ever slips the
    # scam gate can't stretch the axis and flatten every real bucket. Values
    # above the ceiling fold into the top bucket. Ceiling matches the stage-1
    # gate's hard-reject bound (scam.rules.GATE_PRICE_MAX).
    if hi <= lo:
        return {"buckets": [{"min": round(lo), "max": round(lo), "count": n}], "n": n}
    rows = conn.execute(
        f"""
        WITH idx AS (
          -- width_bucket bins are right-open [lo, hi) in n_buckets steps;
          -- clamp folds sub-lo underflow (idx 0) and hi+ overflow (idx n+1),
          -- e.g. a clamped-price outlier, into the first/last bucket rather
          -- than dropping them.
          SELECT greatest(1, least(%(n_buckets)s,
                   width_bucket(price, %(lo)s, %(hi)s, %(n_buckets)s))) AS i
          FROM ({_DIST_SCOPE}) s
        ),
        counts AS (SELECT i, count(*) AS c FROM idx GROUP BY i)
        SELECT gs.i,
               %(lo)s + (gs.i - 1) * %(width)s AS bmin,
               %(lo)s + gs.i * %(width)s AS bmax,
               coalesce(counts.c, 0) AS count
        FROM generate_series(1, %(n_buckets)s) AS gs(i)
        LEFT JOIN counts ON counts.i = gs.i
        ORDER BY gs.i
        """,
        {**p, "n_buckets": n_buckets, "lo": lo, "hi": hi,
         "width": (hi - lo) / n_buckets},
    ).fetchall()
    buckets = [{"min": round(bmin), "max": round(bmax), "count": c}
               for _, bmin, bmax, c in rows]
    return {"buckets": buckets, "n": n}


def budget(conn: psycopg.Connection, max_price: int, beds: int | None) -> dict:
    """"What does $X get me?" over ACTIVE, priced listings (optionally one bed
    count): affordable count + share of market, per-neighborhood affordability,
    beds mix under budget, and median sqft under budget vs the whole market. The
    market universe = active listings with a price (matching the beds filter)."""
    p = {"max": max_price, "beds": beds}

    total, affordable, sqft_aff, sqft_all = conn.execute(
        """
        SELECT count(*),
               count(*) FILTER (WHERE price <= %(max)s),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY sqft)
                 FILTER (WHERE price <= %(max)s AND sqft IS NOT NULL),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY sqft)
                 FILTER (WHERE sqft IS NOT NULL)
        FROM listings
        WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL
          AND (%(beds)s::int IS NULL OR beds = %(beds)s)
        """,
        p,
    ).fetchone()

    # Per-neighborhood, most-affordable first (bar descends). Well-sampled
    # markets rank ahead of thin ones (BUDGET_MIN_SAMPLE), then by share, then by
    # raw affordable count so a big market outranks a 1/1 = 100% fluke.
    hoods = conn.execute(
        """
        SELECT n.id, n.name,
               count(*) FILTER (WHERE l.price <= %(max)s) AS affordable,
               count(*) AS total
        FROM listings l JOIN neighborhoods n ON n.id = l.neighborhood_id
        WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL AND l.price IS NOT NULL
          AND (%(beds)s::int IS NULL OR l.beds = %(beds)s)
        GROUP BY n.id, n.name
        ORDER BY (count(*) >= %(min_sample)s) DESC,
                 (count(*) FILTER (WHERE l.price <= %(max)s))::float / count(*) DESC,
                 count(*) FILTER (WHERE l.price <= %(max)s) DESC, n.name
        """,
        {**p, "min_sample": BUDGET_MIN_SAMPLE},
    ).fetchall()

    beds_mix = conn.execute(
        """
        SELECT beds, count(*) FROM listings
        WHERE delisted_at IS NULL AND hidden_at IS NULL
          AND price IS NOT NULL AND price <= %(max)s AND beds IS NOT NULL
          AND (%(beds)s::int IS NULL OR beds = %(beds)s)
        GROUP BY beds ORDER BY beds
        """,
        p,
    ).fetchall()

    return {
        "max_price": max_price,
        "beds": beds,
        "total_active": total,
        "affordable": affordable,
        "affordable_pct": round(affordable / total, 4) if total else 0.0,
        "neighborhoods": [
            {"neighborhood_id": nid, "name": name, "affordable": aff,
             "total": tot, "pct": round(aff / tot, 4) if tot else 0.0}
            for nid, name, aff, tot in hoods
        ],
        "beds_mix": [{"beds": b, "count": c} for b, c in beds_mix],
        "median_sqft_affordable": round(sqft_aff) if sqft_aff is not None else None,
        "median_sqft_overall": round(sqft_all) if sqft_all is not None else None,
    }


def inventory(conn: psycopg.Connection, hood: int | None,
              beds: int | None) -> dict:
    """Active-listing beds mix + the headline median rent under the same
    hood/beds filter. median_rent is the true median of active prices (null when
    no priced rows) — the Dashboard KPI, not a mean of per-bed medians."""
    p = {"hood": hood, "beds": beds}
    rows = conn.execute(
        """
        SELECT beds, count(*) FROM listings
        WHERE delisted_at IS NULL AND hidden_at IS NULL AND beds IS NOT NULL
          AND (%(hood)s::int IS NULL OR neighborhood_id = %(hood)s)
          AND (%(beds)s::int IS NULL OR beds = %(beds)s)
        GROUP BY beds ORDER BY beds
        """,
        p,
    ).fetchall()
    median = conn.execute(
        """
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY price) FROM listings
        WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL
          AND (%(hood)s::int IS NULL OR neighborhood_id = %(hood)s)
          AND (%(beds)s::int IS NULL OR beds = %(beds)s)
        """,
        p,
    ).fetchone()[0]
    return {"counts": [{"beds": b, "count": c} for b, c in rows],
            "median_rent": round(median) if median is not None else None}


def scam_rate(conn: psycopg.Connection, since: datetime | None) -> dict:
    rows = conn.execute(
        """
        WITH rej AS (
          SELECT date_trunc('day', rejected_at)::date AS day,
                 count(*) FILTER (WHERE stage = 'rule') AS rr,
                 count(*) FILTER (WHERE stage = 'llm') AS rl,
                 count(*) AS rt   -- all stages incl 'retro' soft-hides; feeds the rate
          FROM rejected_listings
          WHERE (%(since)s::timestamptz IS NULL OR rejected_at >= %(since)s)
          GROUP BY 1
        ),
        acc AS (
          -- Hidden rows carry a 'retro' rejection row, so they must not also count
          -- as accepted; exclude them here to avoid double-counting.
          SELECT date_trunc('day', first_seen)::date AS day, count(*) AS a
          FROM listings
          WHERE hidden_at IS NULL
            AND (%(since)s::timestamptz IS NULL OR first_seen >= %(since)s)
          GROUP BY 1
        )
        SELECT COALESCE(rej.day, acc.day) AS day,
               COALESCE(rej.rr, 0), COALESCE(rej.rl, 0), COALESCE(rej.rt, 0),
               COALESCE(acc.a, 0)
        FROM rej FULL OUTER JOIN acc ON rej.day = acc.day
        ORDER BY 1
        """,
        {"since": since},
    ).fetchall()
    points, tot_rej, tot_all = [], 0, 0
    for day, rr, rl, rej, a in rows:
        denom = rej + a
        points.append({
            "day": day, "rejected_rule": rr, "rejected_llm": rl, "accepted": a,
            "scam_rate": round(rej / denom, 4) if denom else 0.0,
        })
        tot_rej += rej
        tot_all += denom
    overall = round(tot_rej / tot_all, 4) if tot_all else 0.0
    return {"points": points, "overall_rate": overall}


# Gate-accuracy proof window (§6 persistence tradeoff): a wrongful hide counts
# as "proven legit" only once its live-recheck outcome has held for this long
# past hidden_at -- a listing rechecked live the day after hiding it hasn't
# proven anything yet.
WRONGFUL_HIDE_PROOF_DAYS = 30


def gate_accuracy(conn: psycopg.Connection, days: int = 30) -> dict:
    """M1 escape rate: of listings accepted in the window (scam_rate's own
    'accepted' definition -- hidden_at IS NULL, first_seen >= since), what
    fraction did Craigslist itself later catch (retro-hidden as cl_flagged)?
    That retro-hide can land any time after acceptance, so its own window is
    hidden_at, not first_seen -- the two counts are related but not a strict
    numerator/denominator of the same cohort.

    M2 wrongful-hide rate: of listings WE hid in the window for a reason other
    than cl_flagged, what fraction has the hidden-recheck pass since proven
    legit -- delisted organically (expired/deleted, never flagged) or still
    live WRONGFUL_HIDE_PROOF_DAYS+ after the hide (long enough that "CL just
    hasn't gotten to it yet" stops being a plausible excuse)?

    Quarantine rows (``hidden_reason LIKE 'quarantine:%'`` -- DESIGN §6
    ingest-reject audit copies) are excluded from M2's cohort: M2 measures
    false positives from the SWEEP's own hides, and mixing in ingest-time rule
    rejects would muddy that read. Their recheck outcomes still feed the
    hidden-recheck pass itself (persist.hidden_needing_recheck has no reason
    filter) -- this is that data's future hard-reject FP audit, just not
    folded into M2.
    """
    since = datetime.now(timezone.utc) - timedelta(days=days)
    m1_num, m1_den = conn.execute(
        """
        SELECT
          (SELECT count(*) FROM listings
           WHERE hidden_reason = 'cl_flagged' AND hidden_at >= %(since)s),
          (SELECT count(*) FROM listings
           WHERE hidden_at IS NULL AND first_seen >= %(since)s)
        """,
        {"since": since},
    ).fetchone()
    m2_den, m2_num = conn.execute(
        """
        WITH hidden AS (
          SELECT hidden_at, hidden_rechecked_at, hidden_recheck_outcome
          FROM listings
          WHERE hidden_at >= %(since)s
            AND hidden_reason IS DISTINCT FROM 'cl_flagged'
            AND hidden_reason NOT LIKE 'quarantine:%%'
        )
        SELECT count(*),
               count(*) FILTER (
                 WHERE hidden_recheck_outcome IN ('expired', 'deleted')
                    OR (hidden_recheck_outcome = 'live'
                        AND hidden_rechecked_at
                          >= hidden_at + make_interval(days => %(proof_days)s))
               )
        FROM hidden
        """,
        {"since": since, "proof_days": WRONGFUL_HIDE_PROOF_DAYS},
    ).fetchone()
    return {
        "days": days,
        "m1_escape_rate": round(m1_num / m1_den, 4) if m1_den else 0.0,
        "m1_flagged_after_accept": m1_num,
        "m1_accepted": m1_den,
        "m2_wrongful_hide_rate": round(m2_num / m2_den, 4) if m2_den else 0.0,
        "m2_proven_legit": m2_num,
        "m2_hidden_non_flagged": m2_den,
    }


def price_cuts(conn: psycopg.Connection, since: datetime | None) -> dict:
    events = conn.execute(
        """
        WITH reposts AS (
          SELECT date_trunc('day', first_seen)::date AS day, count(*) AS reposts
          FROM (
            SELECT first_seen,
                   row_number() OVER (PARTITION BY repost_group_id
                                      ORDER BY first_seen, cl_post_id) AS rn
            FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL
          ) r
          WHERE rn > 1 AND (%(since)s::timestamptz IS NULL OR first_seen >= %(since)s)
          GROUP BY 1
        ),
        cuts AS (
          SELECT date_trunc('day', observed_at)::date AS day, count(*) AS price_cuts
          FROM (
            SELECT observed_at, price,
                   lag(price) OVER (PARTITION BY cl_post_id
                                    ORDER BY observed_at, id) AS prev
            FROM price_history
          ) p
          WHERE prev IS NOT NULL AND price < prev
            AND (%(since)s::timestamptz IS NULL OR observed_at >= %(since)s)
          GROUP BY 1
        )
        SELECT COALESCE(reposts.day, cuts.day) AS day,
               COALESCE(reposts.reposts, 0), COALESCE(cuts.price_cuts, 0)
        FROM reposts FULL OUTER JOIN cuts ON reposts.day = cuts.day
        ORDER BY 1
        """,
        {"since": since},
    ).fetchall()
    # Per-listing, not per-event: a listing cut 3 times should contribute ONE
    # value to the average, not 3 (which over-weights choppy repricers). `since`
    # gates which listings are in scope (had a qualifying cut event in the
    # window); the magnitude averaged is each listing's whole-lifecycle
    # first->last drop, mirroring negotiation()'s _TOTAL_CUT_PCT grain.
    avg = conn.execute(
        """
        WITH cut_listings AS (
          SELECT DISTINCT cl_post_id
          FROM (
            SELECT cl_post_id, observed_at, price,
                   lag(price) OVER (PARTITION BY cl_post_id
                                    ORDER BY observed_at, id) AS prev
            FROM price_history
          ) p
          WHERE prev IS NOT NULL AND price < prev
            AND (%(since)s::timestamptz IS NULL OR observed_at >= %(since)s)
        ),
        ph AS (
          SELECT cl_post_id,
                 (array_agg(price ORDER BY observed_at, id))[1] AS first_price,
                 (array_agg(price ORDER BY observed_at DESC, id DESC))[1] AS last_price
          FROM price_history
          GROUP BY cl_post_id
        )
        SELECT avg((ph.first_price - ph.last_price)::numeric / ph.first_price * 100)
        FROM cut_listings cl JOIN ph ON ph.cl_post_id = cl.cl_post_id
        WHERE ph.last_price < ph.first_price
        """,
        {"since": since},
    ).fetchone()[0]
    return {
        "events": [{"day": d, "reposts": rp, "price_cuts": pc} for d, rp, pc in events],
        "avg_cut_pct": round(float(avg), 1) if avg is not None else None,
    }


# --- negotiation dashboard -------------------------------------------------

# Group-aware market start + trailing-90d delisted set, shared by the
# time-to-delist rollups. min(posted_at, first_seen) across a repost group =
# true time on market (matches _START / mv_delist_norms).
_NEG_DTD_CTE = """
    WITH g AS (
      SELECT repost_group_id, min(LEAST(posted_at, first_seen)) AS gs
      FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL GROUP BY 1
    ),
    d AS (
      SELECT l.neighborhood_id, l.beds,
             extract(epoch from (l.delisted_at
               - COALESCE(g.gs, LEAST(l.posted_at, l.first_seen)))) / 86400.0 AS dtd
      FROM listings l LEFT JOIN g ON g.repost_group_id = l.repost_group_id
      WHERE l.delisted_at IS NOT NULL AND l.hidden_at IS NULL
        AND l.delisted_at >= now() - interval '90 days'
        AND l.beds IS NOT NULL
        AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
        AND (%(beds)s::int IS NULL OR l.beds = %(beds)s)
    )
"""

# Cut-depth histogram edges (magnitude of the net cut, as fractions). Right-open
# bins; the last is unbounded above.
_CUT_DEPTH_EDGES = [0.02, 0.05, 0.10, 0.15]


def negotiation(conn: psycopg.Connection, hood: int | None,
                beds: int | None) -> dict:
    """Negotiation-intelligence dashboard, honoring optional hood/beds filters:
    time-to-delist by beds and by hood, days-to-first-cut, cut-depth histogram,
    the biggest active cuts, and the active leverage-tier mix."""
    p = {"hood": hood, "beds": beds}

    by_beds = [
        {"beds": b, "median_days": round(m, 1) if m is not None else None, "n": n}
        for b, m, n in conn.execute(
            _NEG_DTD_CTE + """
            SELECT beds, percentile_cont(0.5) WITHIN GROUP (ORDER BY dtd), count(*)
            FROM d GROUP BY beds ORDER BY beds
            """, p).fetchall()
    ]
    by_hood = [
        {"neighborhood_id": nid, "name": name,
         "median_days": round(m, 1) if m is not None else None, "n": n}
        for nid, name, m, n in conn.execute(
            _NEG_DTD_CTE + """
            SELECT d.neighborhood_id, nb.name,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY dtd), count(*)
            FROM d JOIN neighborhoods nb ON nb.id = d.neighborhood_id
            GROUP BY d.neighborhood_id, nb.name ORDER BY nb.name
            """, p).fetchall()
    ]

    # Days from market start to the FIRST observed price decrease, per listing.
    fc_med, fc_n = conn.execute(
        """
        WITH g AS (
          SELECT repost_group_id, min(LEAST(posted_at, first_seen)) AS gs
          FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL GROUP BY 1
        ),
        ch AS (
          SELECT cl_post_id, price, observed_at,
                 lag(price) OVER (PARTITION BY cl_post_id
                                  ORDER BY observed_at, id) AS prev
          FROM price_history
        ),
        fc AS (
          SELECT cl_post_id, min(observed_at) FILTER (WHERE price < prev) AS at
          FROM ch GROUP BY cl_post_id
        )
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY days), count(*)
        FROM (
          SELECT extract(epoch from (fc.at
                   - COALESCE(g.gs, LEAST(l.posted_at, l.first_seen)))) / 86400.0
                   AS days
          FROM listings l
          JOIN fc ON fc.cl_post_id = l.cl_post_id
          LEFT JOIN g ON g.repost_group_id = l.repost_group_id
          WHERE fc.at IS NOT NULL AND l.hidden_at IS NULL
            AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
            AND (%(beds)s::int IS NULL OR l.beds = %(beds)s)
        ) x
        """, p).fetchone()
    days_to_first_cut = {
        "median_days": round(fc_med, 1) if fc_med is not None else None,
        "n": fc_n,
    }

    # Cut-depth histogram over listings with a NET cut (magnitude = -total_cut_pct).
    filters = " ,".join(
        f"count(*) FILTER (WHERE mag >= {lo} AND mag < {hi})"
        for lo, hi in zip([0.0] + _CUT_DEPTH_EDGES, _CUT_DEPTH_EDGES + [1e9])
    )
    depth_counts = conn.execute(
        f"""
        WITH tot AS (
          SELECT cl_post_id,
                 (array_agg(price ORDER BY observed_at, id))[1] AS first_price,
                 (array_agg(price ORDER BY observed_at DESC, id DESC))[1] AS last_price,
                 count(*) AS n
          FROM price_history GROUP BY cl_post_id
        ),
        cut AS (
          SELECT -(t.last_price - t.first_price)::float / t.first_price AS mag
          FROM tot t JOIN listings l ON l.cl_post_id = t.cl_post_id
          WHERE t.n >= 2 AND t.last_price < t.first_price AND l.hidden_at IS NULL
            AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
            AND (%(beds)s::int IS NULL OR l.beds = %(beds)s)
        )
        SELECT {filters} FROM cut
        """, p).fetchone()
    edges = [0.0] + _CUT_DEPTH_EDGES + [1.0]
    cut_depth = [
        {"min": edges[i], "max": edges[i + 1], "count": depth_counts[i]}
        for i in range(len(_CUT_DEPTH_EDGES) + 1)
    ]

    biggest_active_cuts = [
        {"cl_post_id": cid, "title": title, "price": price,
         "initial_price": init, "cut_pct": round(pct, 4) if pct is not None else None,
         "neighborhood": name, "days_on_market": round(dom) if dom is not None else None}
        for cid, title, price, init, pct, name, dom in conn.execute(
            """
            WITH g AS (
              SELECT repost_group_id, min(LEAST(posted_at, first_seen)) AS gs
              FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL GROUP BY 1
            ),
            tot AS (
              SELECT cl_post_id,
                     (array_agg(price ORDER BY observed_at, id))[1] AS first_price,
                     (array_agg(price ORDER BY observed_at DESC, id DESC))[1] AS last_price,
                     count(*) AS n
              FROM price_history GROUP BY cl_post_id
            )
            SELECT l.cl_post_id, l.title, l.price, t.first_price,
                   (t.last_price - t.first_price)::float / t.first_price AS cut_pct,
                   n.name,
                   extract(epoch from (now()
                     - COALESCE(g.gs, LEAST(l.posted_at, l.first_seen)))) / 86400.0
              AS dom
            FROM listings l
            JOIN tot t ON t.cl_post_id = l.cl_post_id
            LEFT JOIN neighborhoods n ON n.id = l.neighborhood_id
            LEFT JOIN g ON g.repost_group_id = l.repost_group_id
            WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL
              AND t.n >= 2 AND t.last_price < t.first_price
              AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
              AND (%(beds)s::int IS NULL OR l.beds = %(beds)s)
            ORDER BY cut_pct ASC, l.cl_post_id
            LIMIT 10
            """, p).fetchall()
    ]

    mix = {"strong": 0, "moderate": 0, "limited": 0, "insufficient": 0}
    rows = conn.execute(
        f"""
        {_CTES}
        SELECT ({_LEV_TIER_SQL}) AS tier, count(*)
        {_ROW_JOINS}
        WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL
          AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
          AND (%(beds)s::int IS NULL OR l.beds = %(beds)s)
        GROUP BY 1
        """,
        {**p, "comp_min": COMP_MIN_SAMPLE, **_lev_params()},
    ).fetchall()
    for tier, count in rows:
        mix["insufficient" if tier is None else tier] = count

    return {
        "time_to_delist": {"by_beds": by_beds, "by_hood": by_hood},
        "days_to_first_cut": days_to_first_cut,
        "cut_depth": cut_depth,
        "biggest_active_cuts": biggest_active_cuts,
        "leverage_mix": mix,
    }


# --- listings --------------------------------------------------------------

# Two set-wise CTEs joined once per row (no N+1):
#   comps — active hood x beds comp medians (>= COMP_MIN_SAMPLE) for vs_market /
#           value=good.
#   cuts  — each listing's MOST RECENT price change (price <> previous observed
#           price). A decrease surfaces as price_cut; a raise/no-change yields
#           NULL cut fields. lag() compares to the prior row, whose price equals
#           the last distinct price (consecutive equals collapse), so it is the
#           true previous price.
#   groups — per repost_group_id: total members (repost_count) and the earliest
#           market start (group_start = min(posted_at, first_seen) across members
#           = true time on market). Counts ALL members incl. delisted ones —
#           renters care about total repost churn.
_CTES = f"""
    WITH comps AS ({comps.hood_beds_median_cte('comp_min')}),
    groups AS (
      SELECT repost_group_id, count(*) AS repost_count,
             min(LEAST(posted_at, first_seen)) AS group_start
      FROM listings
      WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL
      GROUP BY repost_group_id
    ),
    cuts AS (
      SELECT DISTINCT ON (cl_post_id)
             cl_post_id, price, prev, observed_at
      FROM (
        SELECT cl_post_id, price, observed_at, id,
               lag(price) OVER (PARTITION BY cl_post_id
                                ORDER BY observed_at, id) AS prev
        FROM price_history
      ) t
      WHERE prev IS NOT NULL AND price <> prev
      ORDER BY cl_post_id, observed_at DESC, id DESC
    ),
    ph AS (
      -- Per-listing price span: earliest→latest observed price + sample count,
      -- for final/initial price and the whole-lifecycle total_cut_pct.
      SELECT cl_post_id,
             (array_agg(price ORDER BY observed_at, id))[1] AS first_price,
             (array_agg(price ORDER BY observed_at DESC, id DESC))[1] AS last_price,
             count(*) AS n
      FROM price_history GROUP BY cl_post_id
    ),
    pos AS (
      -- Each listing's (active OR delisted) price rank in the DEDUPED active
      -- hood x beds comp bucket (comps.deduped_comps_sql — a repost farm's own
      -- dupes must not inflate its own comp count any more than in the gate's
      -- median): share of deduped comps priced at/below it — the SAME formula
      -- as _listing_comps.percentile, so leverage.price_position is one
      -- source of truth with the comps block. Convention: an active subject's
      -- OWN repost group is one of the deduped comps it's ranked against
      -- (== cume_dist); a delisted subject naturally isn't. Null-hood/beds/
      -- price rows are excluded.
      --
      -- O(n log n): one sorted pass instead of the listings x listings
      -- self-join this used to be. The comp population (`is_comp`=true) is
      -- the deduped set, one row per physical unit; every listing (comp or
      -- not) also gets its own row at its own raw price so it lands at the
      -- right spot in the ORDER BY. A RANGE frame ordered by price groups
      -- price ties into one peer group (so a tie counts exactly like the old
      -- `a.price <= l.price`), and FILTER restricts the running count to comp
      -- rows. This yields every listing's fraction — including a delisted
      -- subject's rank against the active comps in its bucket — in a single
      -- windowed scan.
      SELECT cl_post_id, pctile FROM (
        SELECT cl_post_id,
               count(*) FILTER (WHERE is_comp) OVER (
                 PARTITION BY neighborhood_id, beds ORDER BY price
                 RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
               )::float
               / NULLIF(count(*) FILTER (WHERE is_comp)
                          OVER (PARTITION BY neighborhood_id, beds), 0) AS pctile
        FROM (
          SELECT NULL::bigint AS cl_post_id, neighborhood_id, beds, price,
                 TRUE AS is_comp
          FROM ({comps.deduped_comps_sql()}) dedup
          UNION ALL
          SELECT cl_post_id, neighborhood_id, beds, price, FALSE AS is_comp
          FROM listings
          WHERE hidden_at IS NULL AND price IS NOT NULL
            AND neighborhood_id IS NOT NULL AND beds IS NOT NULL
        ) u
      ) windowed
      WHERE cl_post_id IS NOT NULL
    ),
    cutcnt AS (
      -- Count of downward price changes over each listing's history (leverage.cuts).
      SELECT cl_post_id, count(*) FILTER (WHERE price < prev) AS n_cuts
      FROM (
        SELECT cl_post_id, price,
               lag(price) OVER (PARTITION BY cl_post_id
                                ORDER BY observed_at, id) AS prev
        FROM price_history
      ) t
      GROUP BY cl_post_id
    )
"""


# Shared joins for the list/detail row projection AND the count query (so the
# leverage filter/tier expression resolves everywhere). Requires the _CTES.
# dnh = the hood x beds delist-norm row; dnc = the citywide (NULL-hood) per-beds
# fallback row — both from the mv_delist_norms matview.
_ROW_JOINS = """
    FROM listings l
    LEFT JOIN neighborhoods n ON n.id = l.neighborhood_id
    LEFT JOIN comps c ON c.neighborhood_id = l.neighborhood_id AND c.beds = l.beds
    LEFT JOIN cuts cu ON cu.cl_post_id = l.cl_post_id
    LEFT JOIN groups g ON g.repost_group_id = l.repost_group_id
    LEFT JOIN ph ON ph.cl_post_id = l.cl_post_id
    LEFT JOIN pos ON pos.cl_post_id = l.cl_post_id
    LEFT JOIN cutcnt cc ON cc.cl_post_id = l.cl_post_id
    LEFT JOIN mv_delist_norms dnh
      ON dnh.neighborhood_id = l.neighborhood_id AND dnh.beds = l.beds
    LEFT JOIN mv_delist_norms dnc
      ON dnc.neighborhood_id IS NULL AND dnc.beds = l.beds
"""

# Whole-lifecycle net price change, rounded — mirrored by leverage.cuts and the
# tier's cut-depth point so the SQL filter and the Python block never diverge.
_TOTAL_CUT_PCT = ("CASE WHEN ph.n >= 2 THEN round((ph.last_price - ph.first_price)"
                  "::numeric / ph.first_price, 4)::float END")


# Shared row projection (list + detail): the Listing columns (r[0..21]) followed
# by the raw leverage inputs (r[22..27]) that _leverage() feeds to
# leverage.assess() for the tier + detail block, then r[28] the comps_degenerate
# sample-honesty flag. Requires _ROW_JOINS.
_ROW_SELECT = f"""
    SELECT l.cl_post_id, l.title, l.price, l.beds, l.baths::float, l.sqft,
           n.name AS neighborhood, l.posted_at, l.first_seen,
           round({_DOM})::int AS days_on_market, l.url, l.concessions,
           round((l.price / c.median - 1)::numeric, 4)::float AS vs_market,
           c.n::int AS comp_count,
           CASE WHEN cu.price < cu.prev THEN cu.price - cu.prev END AS cut_amount,
           round({_CUT_PCT}::numeric, 4)::float AS cut_pct,
           CASE WHEN cu.price < cu.prev THEN cu.observed_at END AS cut_since,
           COALESCE(g.repost_count, 1)::int AS repost_count,
           {_START} AS group_first_seen,
           l.attrs, l.delisted_at,
           {_TOTAL_CUT_PCT} AS total_cut_pct,
           pos.pctile AS lev_pctile,
           COALESCE(cc.n_cuts, 0)::int AS lev_cut_count,
           dnh.median_days AS lev_hood_median, dnh.n::int AS lev_hood_n,
           dnc.median_days AS lev_city_median, dnc.n::int AS lev_city_n,
           (c.n IS NULL OR c.min_price = c.max_price) AS comps_degenerate
    {_ROW_JOINS}
"""


# SQL rendering of leverage.assess()'s tier, parameterized by the leverage
# module's constants (bound via _lev_params) — used ONLY for the WHERE filter and
# the leverage_mix rollup, so list/detail display stay Python-sourced. A test
# asserts this agrees with leverage.assess() over seeded rows.
_LEV_PCTILE = f"CASE WHEN c.n >= %(comp_min)s THEN pos.pctile END"
_LEV_NORM = ("CASE WHEN dnh.n >= %(lev_norm_min)s "
             "AND dnh.median_days >= %(lev_min_credible_norm)s THEN dnh.median_days "
             "WHEN dnc.n >= %(lev_norm_min)s "
             "AND dnc.median_days >= %(lev_min_credible_norm)s THEN dnc.median_days END")
_LEV_POINTS = f"""(
    (CASE WHEN round({_DOM}) / NULLIF({_LEV_NORM}, 0) > %(lev_stale_ratio)s
          THEN 1 ELSE 0 END)
  + (CASE WHEN COALESCE(cc.n_cuts, 0) >= 1 THEN 1 ELSE 0 END)
  + (CASE WHEN {_TOTAL_CUT_PCT} <= -%(lev_cut_depth)s THEN 1 ELSE 0 END)
  + (CASE WHEN COALESCE(g.repost_count, 1) >= %(lev_repost_size)s THEN 1 ELSE 0 END)
  + (CASE WHEN {_LEV_PCTILE} >= %(lev_price_hi)s
          AND COALESCE(c.n, 0) >= %(lev_comp_hi)s THEN 1 ELSE 0 END)
)"""
_LEV_TIER_SQL = f"""
    CASE WHEN {_LEV_PCTILE} IS NULL AND {_LEV_NORM} IS NULL THEN NULL
         WHEN {_LEV_POINTS} >= %(lev_strong_min)s THEN 'strong'
         WHEN {_LEV_POINTS} >= %(lev_moderate_min)s THEN 'moderate'
         ELSE 'limited' END
"""

# Tier → sortable rank for sort=lev (strong first; NULL/insufficient last). Wraps
# _LEV_TIER_SQL so the ordering can never drift from the tier definition.
_LEV_RANK_SQL = f"""
    CASE ({_LEV_TIER_SQL})
      WHEN 'strong' THEN 0 WHEN 'moderate' THEN 1 WHEN 'limited' THEN 2 ELSE 3 END
"""


def _lev_params() -> dict:
    """Leverage thresholds as query params — single source is leverage.py."""
    return {
        "lev_norm_min": leverage.NORM_MIN_SAMPLE,
        "lev_min_credible_norm": leverage.MIN_CREDIBLE_NORM_DAYS,
        "lev_stale_ratio": leverage.STALE_RATIO,
        "lev_cut_depth": leverage.CUT_DEPTH,
        "lev_repost_size": leverage.REPOST_SIZE,
        "lev_price_hi": leverage.PRICE_POSITION_HI,
        "lev_comp_hi": leverage.COMPETITION_HI,
        "lev_strong_min": leverage.STRONG_MIN_POINTS,
        "lev_moderate_min": leverage.MODERATE_MIN_POINTS,
    }


def _leverage(r: tuple) -> dict:
    """leverage.assess() over a _ROW_SELECT tuple (r[22..27] are the raw inputs)."""
    group_days = None
    if r[18] is not None:
        group_days = max(0, round(
            (datetime.now(timezone.utc) - r[18]).total_seconds() / 86400))
    return leverage.assess(
        percentile=r[22], comp_n=r[13], dom=r[9],
        hood_median=r[24], hood_n=r[25], city_median=r[26], city_n=r[27],
        cut_count=r[23], total_cut_pct=r[21],
        group_size=r[17], group_days=group_days,
    )


def _row(r: tuple) -> dict:
    """Map a _ROW_SELECT tuple to the Listing shape. final_price/total_cut_pct
    are surfaced only for delisted rows (a "final" price is meaningless while
    active); delisted_at is the raw column (null on actives)."""
    delisted = r[20]
    return {
        "cl_post_id": r[0], "title": r[1], "price": r[2], "beds": r[3],
        "baths": r[4], "sqft": r[5], "neighborhood": r[6], "posted_at": r[7],
        "first_seen": r[8], "days_on_market": r[9], "url": r[10],
        "concessions": r[11], "vs_market": r[12],
        "comp_count": r[13] if r[12] is not None else None,
        # Low-confidence caveat for vs_market/leverage: thin (< COMP_MIN_SAMPLE,
        # comp_count None) OR zero price spread (a percentile/vs-market rank over
        # one price point is meaningless even though the number still computes).
        "comps_degenerate": r[28],
        "price_cut": ({"amount": r[14], "pct": r[15], "since": r[16]}
                      if r[14] is not None else None),
        "repost_count": r[17], "group_first_seen": r[18],
        "amenities": _amenities(r[19]),
        "delisted_at": delisted,
        "final_price": r[2] if delisted is not None else None,
        "total_cut_pct": r[21] if delisted is not None else None,
        "leverage_tier": _leverage(r)["tier"],
    }


def listings(conn: psycopg.Connection, *, hood: int | None, beds: int | None,
             min_price: int | None, max_price: int | None, min_sqft: int | None,
             has_concession: bool | None,
             has_price_cut: bool | None, value: str | None,
             first_seen_hours: int | None, min_dom: int | None,
             reposted: bool | None, pets: str | None,
             laundry_in_unit: bool | None, parking: bool | None,
             housing_type: str | None, sort: str | None,
             status: str = "active", leverage_tier: str | None = None,
             page: int, page_size: int = 25) -> dict:
    # Hidden = scam-suspect soft-hide; excluded from every status (incl. 'all').
    where = [NOT_HIDDEN_SQL]
    params = {"comp_min": COMP_MIN_SAMPLE, **_lev_params()}
    if hood is not None:
        where.append("l.neighborhood_id = %(hood)s"); params["hood"] = hood
    if beds is not None:
        where.append("l.beds = %(beds)s"); params["beds"] = beds
    if min_price is not None:
        where.append("l.price >= %(min_price)s"); params["min_price"] = min_price
    if max_price is not None:
        where.append("l.price <= %(max_price)s"); params["max_price"] = max_price
    if min_sqft is not None:
        where.append("l.sqft >= %(min_sqft)s"); params["min_sqft"] = min_sqft
    # Visibility: single default-deny knob. 'active' (default) restricts to live
    # rows; 'delisted' browses the archive (default sort delisted_at desc); 'all'
    # is the explicit escape hatch that applies no delisted_at predicate.
    if status == "active":
        where.append(ACTIVE_SQL)
    elif status == "delisted":
        where.append(DELISTED_SQL)
    # Active-only leverage windows; meaningless on frozen delisted rows, so they
    # are IGNORED when status=delisted (documented contract).
    if status != "delisted":
        if first_seen_hours is not None:
            where.append("l.first_seen >= now() - make_interval(hours => %(fsh)s)")
            params["fsh"] = first_seen_hours
        if min_dom is not None:
            # Stale-listing leverage: long-listed actives are negotiable. Restrict
            # to active (frozen DOM on delisted rows isn't leverage) and match the
            # displayed rounded days_on_market at the boundary.
            where.append(f"{ACTIVE_SQL} AND round({_DOM}) >= %(min_dom)s")
            params["min_dom"] = min_dom
    if has_concession:
        where.append("cardinality(l.concessions) > 0")
    if has_price_cut:
        where.append("cu.price < cu.prev")
    if reposted:
        # Reposted = the row belongs to a repost group of >= 2 (problem unit or
        # bait pricing). Null repost_count (ungrouped) fails the comparison.
        where.append("g.repost_count >= 2")
    # Amenity filters over the attrs jsonb (populated as inventory churns).
    if pets == "cat":
        where.append("l.attrs ? 'pets_cat'")
    elif pets == "dog":
        where.append("l.attrs ? 'pets_dog'")
    elif pets == "any":
        where.append("(l.attrs ? 'pets_cat' OR l.attrs ? 'pets_dog')")
    if laundry_in_unit:
        where.append("l.attrs->>'laundry' = 'in_unit'")
    if parking:
        where.append(f"l.attrs->>'parking' IN {_PARKING_HAS_SQL}")
    if housing_type is not None:
        where.append("l.attrs->>'housing_type' = %(housing_type)s")
        params["housing_type"] = housing_type
    if value == "good":
        # vs_market <= VS_MARKET_GOOD  <=>  price <= (1+VS_MARKET_GOOD)*median;
        # NULL median comparison is false → thin buckets excluded, as intended.
        where.append("l.price <= %(good_factor)s * c.median")
        params["good_factor"] = 1 + VS_MARKET_GOOD
    # Leverage tier: 'strong' matches strong only; 'moderate' matches strong +
    # moderate (the negotiable set). Computed in SQL so pagination stays correct;
    # the expression mirrors leverage.assess() (asserted by tests).
    if leverage_tier == "strong":
        where.append(f"({_LEV_TIER_SQL}) = 'strong'")
    elif leverage_tier == "moderate":
        where.append(f"({_LEV_TIER_SQL}) IN ('strong', 'moderate')")
    clause = " AND ".join(where)

    total = conn.execute(
        f"{_CTES} SELECT count(*) {_ROW_JOINS} WHERE {clause}",
        params,
    ).fetchone()[0]

    # Existing default sort, reused as the secondary key for sort=lev.
    default_order = ("l.delisted_at DESC" if status == "delisted"
                     else "l.first_seen DESC")
    if sort == "lev":
        # strong > moderate > limited > NULL (rank pins NULL last). Secondary =
        # the default sort so ties within a tier stay deterministic.
        order = f"({_LEV_RANK_SQL}) ASC, {default_order}"
    elif sort:
        desc = sort.startswith("-")
        col = _SORT_COLS[sort[1:] if desc else sort]
        order = f"{col} {'DESC' if desc else 'ASC'} NULLS LAST"
    else:
        order = default_order

    params |= {"limit": page_size, "offset": (page - 1) * page_size}
    rows = conn.execute(
        f"""
        {_CTES}
        {_ROW_SELECT}
        WHERE {clause}
        ORDER BY {order}, l.cl_post_id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()
    return {"data": [_row(r) for r in rows], "page": page, "total": total}


# --- listing detail --------------------------------------------------------

def listing_detail(conn: psycopg.Connection, cl_post_id: int) -> dict | None:
    """Per-listing intelligence for active OR delisted listings. None → 404
    (unknown or rejected ids are never in `listings`). Response shape is
    additive-friendly: an A2 `leverage` block can slot in without breaking it."""
    row = conn.execute(
        f"{_CTES} {_ROW_SELECT} WHERE l.cl_post_id = %(pid)s AND {NOT_HIDDEN_SQL}",
        {"pid": cl_post_id, "comp_min": COMP_MIN_SAMPLE},
    ).fetchone()
    if row is None:  # unknown, rejected, or hidden
        return None
    listing = _row(row)

    hood, beds, price, posted_at, first_seen, last_seen, delisted_at, gid = \
        conn.execute(
            "SELECT neighborhood_id, beds, price, posted_at, first_seen, "
            "last_seen, delisted_at, repost_group_id "
            "FROM listings WHERE cl_post_id = %s", (cl_post_id,),
        ).fetchone()
    status = "delisted" if delisted_at is not None else "active"

    timeline = [
        {"price": p, "observed_at": o}
        for p, o in conn.execute(
            "SELECT price, observed_at FROM price_history "
            "WHERE cl_post_id = %s ORDER BY observed_at, id", (cl_post_id,),
        ).fetchall()
    ]

    post_mortem = None
    if delisted_at is not None:
        initial = timeline[0]["price"] if timeline else None
        cut = (round((price - initial) / initial, 4)
               if initial and price is not None and price < initial else None)
        post_mortem = {
            "final_price": price, "initial_price": initial, "total_cut_pct": cut,
            "days_tracked": round((delisted_at - first_seen).total_seconds() / 86400),
        }

    return {
        "listing": listing,
        "price_timeline": timeline,
        "comps": _listing_comps(conn, hood, beds, price),
        "repost_group": _repost_group(conn, gid, cl_post_id),
        "lifecycle": {
            "posted_at": posted_at, "first_seen": first_seen,
            "last_seen": last_seen, "delisted_at": delisted_at,
            "days_on_market": listing["days_on_market"], "status": status,
        },
        "post_mortem": post_mortem,
        "leverage": _leverage(row),
    }


def _listing_comps(conn: psycopg.Connection, hood: int | None, beds: int | None,
                   price: int | None) -> dict:
    """Market context over ACTIVE hood x beds comps, ONE ROW PER PHYSICAL UNIT
    (comps.deduped_comps_sql — a repost farm's dupes must not manufacture
    extra comps here any more than in the gate's own median). Stats null
    below COMP_MIN_SAMPLE (sample honesty) but n is always returned.
    percentile = share of the deduped bucket priced at/below this listing
    (its price rank). degenerate flags a thin bucket OR one with zero price
    spread (min == max comp price) — a percentile/median over a single price
    point is technically computable but not a meaningful rank, so the UI
    should caveat it."""
    if hood is None or beds is None:
        return {"n": 0, "median": None, "p25": None, "p75": None,
                "percentile": None, "degenerate": True}
    dedup_sql = comps.deduped_comps_sql(
        "neighborhood_id = %(hood)s AND beds = %(beds)s")
    n, median, p25, p75, pct, lo, hi = conn.execute(
        f"""
        SELECT count(*),
               {comps.MEDIAN_PRICE_SQL},
               percentile_cont(0.25) WITHIN GROUP (ORDER BY price),
               percentile_cont(0.75) WITHIN GROUP (ORDER BY price),
               count(*) FILTER (WHERE price <= %(price)s)::float
                 / NULLIF(count(*), 0),
               min(price), max(price)
        FROM ({dedup_sql}) deduped
        """,
        {"hood": hood, "beds": beds, "price": price},
    ).fetchone()
    if n < COMP_MIN_SAMPLE:
        return {"n": n, "median": None, "p25": None, "p75": None,
                "percentile": None, "degenerate": True}
    return {
        "n": n, "median": round(median), "p25": round(p25), "p75": round(p75),
        "percentile": round(pct, 4) if pct is not None and price is not None
        else None,
        "degenerate": lo == hi,
    }


def _repost_group(conn: psycopg.Connection, gid, self_id: int) -> dict | None:
    """Repost cohort (active + delisted members), earliest first. group_first_seen
    is the group's true market start (min LEAST(posted_at, first_seen))."""
    if gid is None:
        return None
    rows = conn.execute(
        """
        SELECT cl_post_id, title, price, first_seen, delisted_at,
               min(LEAST(posted_at, first_seen)) OVER () AS group_start,
               count(*) OVER () AS total
        FROM listings WHERE repost_group_id = %s AND hidden_at IS NULL
        -- Deterministic across reloads: a bulk scrape can stamp many members the
        -- same first_seen, so cl_post_id is the required tiebreaker.
        ORDER BY first_seen ASC, cl_post_id ASC
        """,
        (gid,),
    ).fetchall()
    if not rows:
        return None
    return {
        "group_id": str(gid), "total_listings": rows[0][6],
        "group_first_seen": rows[0][5],
        "members": [
            {"cl_post_id": r[0], "title": r[1], "price": r[2], "first_seen": r[3],
             "delisted_at": r[4], "is_self": r[0] == self_id}
            for r in rows
        ],
    }


def listings_geo(conn: psycopg.Connection, *, beds: int | None,
                 min_price: int | None, max_price: int | None) -> list[dict]:
    """Compact active + geo-coded listings for the map. Null-geo rows skipped."""
    where = [ACTIVE_SQL, NOT_HIDDEN_SQL, "l.geom IS NOT NULL"]
    params: dict = {}
    if beds is not None:
        where.append("l.beds = %(beds)s"); params["beds"] = beds
    if min_price is not None:
        where.append("l.price >= %(min_price)s"); params["min_price"] = min_price
    if max_price is not None:
        where.append("l.price <= %(max_price)s"); params["max_price"] = max_price
    rows = conn.execute(
        f"""
        SELECT l.cl_post_id,
               round(l.lat::numeric, 3) AS lat, round(l.lng::numeric, 3) AS lng,
               l.price, l.beds, l.title, l.url
        FROM listings l
        WHERE {" AND ".join(where)}
        ORDER BY l.cl_post_id
        """,
        params,
    ).fetchall()
    # Served coords rounded to 3dp (~110m) for privacy; full precision stays in storage
    # for neighborhoods.resolve() / repost.geohash(), which query lat/lng directly.
    return [
        {"cl_post_id": r[0], "lat": float(r[1]), "lng": float(r[2]), "price": r[3],
         "beds": r[4], "title": r[5], "url": r[6]}
        for r in rows
    ]


def concession_stats(conn: psycopg.Connection) -> dict:
    """Concession rate over active listings: overall + per neighborhood."""
    tot, wc = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE cardinality(concessions) > 0) "
        "FROM listings WHERE delisted_at IS NULL AND hidden_at IS NULL"
    ).fetchone()
    rows = conn.execute(
        """
        SELECT n.id, n.name, count(*) AS total,
               count(*) FILTER (WHERE cardinality(l.concessions) > 0) AS wc
        FROM listings l
        JOIN neighborhoods n ON n.id = l.neighborhood_id
        WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL
        GROUP BY n.id, n.name
        ORDER BY n.name
        """
    ).fetchall()
    return {
        "overall_rate": round(wc / tot, 4) if tot else 0.0,
        "total": tot,
        "with_concession": wc,
        "neighborhoods": [
            {"neighborhood_id": nid, "name": name, "total": t,
             "with_concession": w, "rate": round(w / t, 4) if t else 0.0}
            for nid, name, t, w in rows
        ],
    }


# --- market overview -------------------------------------------------------

# Active-listing amenity predicates over attrs jsonb (constant SQL, safe to
# inline). Keys are the market payload's amenity slugs.
_AMENITY_PREDICATES: dict[str, str] = {
    "pets_any": "(attrs ? 'pets_cat' OR attrs ? 'pets_dog')",
    "cat": "attrs ? 'pets_cat'",
    "dog": "attrs ? 'pets_dog'",
    "laundry_in_unit": "attrs->>'laundry' = 'in_unit'",
    "parking": f"attrs->>'parking' IN {_PARKING_HAS_SQL}",
    "furnished": "attrs ? 'is_furnished'",
    "no_smoking": "attrs ? 'no_smoking'",
}

# beds bucket: 0,1,2 verbatim; 3+ collapses larger units. SQL + display label.
_BEDS_BUCKET = "CASE WHEN beds >= 3 THEN 3 ELSE beds END"


def _weighted_median(pairs: list[tuple[float, float | None]]) -> int | None:
    """Weighted mean of per-bucket medians (weight, median); None-median and
    zero-weight buckets skipped. Used to beds-standardize amenity price gaps."""
    num = den = 0.0
    for w, v in pairs:
        if v is not None and w:
            num += w * v
            den += w
    return round(num / den) if den else None


def _agg_amenity(rows: list[tuple]) -> dict:
    """Aggregate per-beds-bucket rows (bucket, total, n_with, med_with,
    med_without) into a single amenity stat. Share is the raw active share.
    The with/without medians are beds-standardized: over buckets where BOTH
    sides have a median (common support) each side is weighted by the bucket's
    total active count — so the price gap reflects the amenity, not a differing
    beds mix. Falls back to each side's own-population weighting when no bucket
    has both sides (e.g. a rare amenity absent from small buckets); documented
    as less strictly comparable."""
    total = sum(r[1] for r in rows)
    n_with = sum(r[2] for r in rows)
    common = [r for r in rows if r[3] is not None and r[4] is not None]
    if common:
        med_with = _weighted_median([(r[1], r[3]) for r in common])
        med_without = _weighted_median([(r[1], r[4]) for r in common])
    else:
        med_with = _weighted_median([(r[2], r[3]) for r in rows])
        med_without = _weighted_median([(r[1] - r[2], r[4]) for r in rows])
    return {
        "share": round(n_with / total, 4) if total else 0.0,
        "median_price": med_with,
        "median_price_without": med_without,
    }


def market(conn: psycopg.Connection) -> dict:
    """Renter market-overview over ALL active listings, SQL-first.

    Sections: price percentiles by beds bucket; 14-day new/delisted supply;
    price-cut prevalence + median cut; per-amenity share and beds-standardized
    price gap; reposted share; and disclosure coverage for the churned-in
    amenity fields (laundry/parking/housing_type have no backfill, so coverage
    grows over time — surface it so shares are read in context).

    by_beds, amenities, reposted_share and coverage all read the same active-
    listings row set, so they're computed in ONE pass via GROUPING SETS: the
    empty set "()" aggregates over all active listings (→ reposted_share,
    coverage, active_total — no price/beds requirement, matching their
    original scope) and the (bucket) set aggregates per beds-bucket with the
    price/beds-not-null requirement moved into FILTER clauses (→ by_beds,
    amenities). Only supply (different date-window scope) and cuts (needs
    price_history, a different base table) stay as separate scans."""
    amenity_select = "".join(
        f""",
           count(*) FILTER (WHERE price IS NOT NULL AND COALESCE({pred}, false))
             AS {key}_n_with,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY price)
             FILTER (WHERE price IS NOT NULL AND COALESCE({pred}, false))
             AS {key}_med_with,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY price)
             FILTER (WHERE price IS NOT NULL AND NOT COALESCE({pred}, false))
             AS {key}_med_without"""
        for key, pred in _AMENITY_PREDICATES.items()
    )
    # dict rows: parse by explicit column alias so a SELECT-list reshuffle can
    # never silently remap values (every column below is aliased).
    with conn.cursor(row_factory=dict_row) as cur:
        agg_rows = cur.execute(
            f"""
            WITH g AS (
              SELECT repost_group_id, count(*) AS rc FROM listings
              WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL GROUP BY 1
            )
            SELECT
              GROUPING({_BEDS_BUCKET}) AS rolled_up, {_BEDS_BUCKET} AS bucket,
              count(*) AS active_total,
              count(*) FILTER (WHERE price IS NOT NULL) AS priced_total,
              percentile_cont(0.10) WITHIN GROUP (ORDER BY price)
                FILTER (WHERE price IS NOT NULL) AS p10,
              percentile_cont(0.25) WITHIN GROUP (ORDER BY price)
                FILTER (WHERE price IS NOT NULL) AS p25,
              percentile_cont(0.50) WITHIN GROUP (ORDER BY price)
                FILTER (WHERE price IS NOT NULL) AS median,
              percentile_cont(0.75) WITHIN GROUP (ORDER BY price)
                FILTER (WHERE price IS NOT NULL) AS p75,
              percentile_cont(0.90) WITHIN GROUP (ORDER BY price)
                FILTER (WHERE price IS NOT NULL) AS p90,
              count(*) FILTER (WHERE g.rc >= 2)::float / NULLIF(count(*), 0)
                AS reposted_share,
              count(*) FILTER (WHERE l.attrs ? 'laundry')::float
                / NULLIF(count(*), 0) AS cov_laundry,
              count(*) FILTER (WHERE l.attrs ? 'parking')::float
                / NULLIF(count(*), 0) AS cov_parking,
              count(*) FILTER (WHERE l.attrs ? 'housing_type')::float
                / NULLIF(count(*), 0) AS cov_housing
              {amenity_select}
            FROM listings l
            LEFT JOIN g ON g.repost_group_id = l.repost_group_id
            WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL
            GROUP BY GROUPING SETS ((), ({_BEDS_BUCKET}))
            ORDER BY bucket
            """
        ).fetchall()

    # "()" set: one row, all active listings regardless of price/beds nullness.
    grand = next(r for r in agg_rows if r["rolled_up"] == 1)
    active_total, reposted_share = grand["active_total"], grand["reposted_share"]
    cov_laundry = grand["cov_laundry"]
    cov_parking, cov_housing = grand["cov_parking"], grand["cov_housing"]

    # "(bucket)" set: per-bucket rows. Keep only buckets with a priced+bedded
    # row (priced_total > 0), matching the original by_beds/amenity queries'
    # `price IS NOT NULL AND beds IS NOT NULL` WHERE — this drops the NULL-beds
    # bucket and any all-NULL-price bucket (whose percentiles would be NULL).
    bucket_rows = [r for r in agg_rows
                   if r["rolled_up"] == 0 and r["bucket"] is not None
                   and r["priced_total"] > 0]

    by_beds = [
        {"beds": r["bucket"], "label": "3+" if r["bucket"] == 3 else str(r["bucket"]),
         "count": r["priced_total"], "p10": round(r["p10"]), "p25": round(r["p25"]),
         "median": round(r["median"]), "p75": round(r["p75"]), "p90": round(r["p90"])}
        for r in bucket_rows
    ]

    amenities_out = [
        {"key": key, **_agg_amenity([
            (r["bucket"], r["priced_total"], r[f"{key}_n_with"],
             r[f"{key}_med_with"], r[f"{key}_med_without"])
            for r in bucket_rows
        ])}
        for key in _AMENITY_PREDICATES
    ]

    supply = [
        {"day": day, "new_count": nc, "delisted_count": dc}
        for day, nc, dc in conn.execute(
            """
            WITH days AS (
              SELECT generate_series(current_date - 13, current_date,
                                     interval '1 day')::date AS day
            ),
            new AS (
              SELECT first_seen::date AS day, count(*) AS c FROM listings
              WHERE first_seen >= current_date - 13 AND hidden_at IS NULL GROUP BY 1
            ),
            del AS (
              SELECT delisted_at::date AS day, count(*) AS c FROM listings
              WHERE delisted_at >= current_date - 13 AND hidden_at IS NULL GROUP BY 1
            )
            SELECT d.day, COALESCE(new.c, 0)::int, COALESCE(del.c, 0)::int
            FROM days d
            LEFT JOIN new ON new.day = d.day
            LEFT JOIN del ON del.day = d.day
            ORDER BY d.day
            """
        ).fetchall()
    ]

    # Cut prevalence over active listings, using each listing's LATEST distinct
    # price change (same lag/DISTINCT-ON semantics as the listings query).
    share_cut, median_cut = conn.execute(
        """
        WITH cut AS (
          SELECT DISTINCT ON (cl_post_id) cl_post_id, price, prev
          FROM (
            SELECT cl_post_id, price, observed_at, id,
                   lag(price) OVER (PARTITION BY cl_post_id
                                    ORDER BY observed_at, id) AS prev
            FROM price_history
          ) t
          WHERE prev IS NOT NULL AND price <> prev
          ORDER BY cl_post_id, observed_at DESC, id DESC
        )
        SELECT count(*) FILTER (WHERE c.price < c.prev)::float
                 / NULLIF(count(a.cl_post_id), 0),
               percentile_cont(0.5) WITHIN GROUP (
                 ORDER BY (c.price - c.prev)::float / c.prev)
                 FILTER (WHERE c.price < c.prev)
        FROM listings a
        LEFT JOIN cut c ON c.cl_post_id = a.cl_post_id
        WHERE a.delisted_at IS NULL AND a.hidden_at IS NULL
        """
    ).fetchone()

    r4 = lambda x: round(x, 4) if x is not None else 0.0
    return {
        "by_beds": by_beds,
        "supply": supply,
        "cuts": {"share_with_cut": r4(share_cut),
                 "median_cut_pct": round(float(median_cut), 4)
                 if median_cut is not None else None},
        "amenities": amenities_out,
        "reposted_share": r4(reposted_share),
        "coverage": {"active_total": active_total, "laundry": r4(cov_laundry),
                     "parking": r4(cov_parking), "housing_type": r4(cov_housing)},
    }


# --- meta ------------------------------------------------------------------

def last_run(conn: psycopg.Connection) -> dict | None:
    row = conn.execute(
        """
        SELECT id, started_at, finished_at, status, pages_fetched, new_count,
               delisted_count, rejected_rule, rejected_regate, rejected_llm,
               parse_errors, llm_failopen, error
        FROM scrape_runs ORDER BY started_at DESC, id DESC LIMIT 1
        """
    ).fetchone()
    if row is None:
        return None
    keys = ("id", "started_at", "finished_at", "status", "pages_fetched",
            "new_count", "delisted_count", "rejected_rule", "rejected_regate",
            "rejected_llm", "parse_errors", "llm_failopen", "error")
    out = dict(zip(keys, row))
    # Stale = a dead scraper: the run's reference time (finished_at, or
    # started_at while still 'running') is older than 2x the scheduled
    # interval, i.e. at least one cycle was silently missed.
    reference = out["finished_at"] or out["started_at"]
    threshold = timedelta(hours=2 * settings.scrape_interval_hours)
    out["stale"] = (datetime.now(timezone.utc) - reference) > threshold
    return out


def neighborhoods(conn: psycopg.Connection) -> list[dict]:
    # COLLATE "C" = byte order (space < letters), matching JS localeCompare so
    # "West of Twin Peaks" precedes "Western Addition"; the DB's en_US collation
    # folds spaces and inverts them.
    rows = conn.execute(
        'SELECT id, name FROM neighborhoods ORDER BY name COLLATE "C"'
    ).fetchall()
    return [{"id": i, "name": n} for i, n in rows]


def neighborhoods_geojson(conn: psycopg.Connection) -> dict:
    """GeoJSON FeatureCollection of neighborhood polygons, each carrying its
    median rent + active inventory (mv_neighborhood_stats) for the choropleth."""
    rows = conn.execute(
        """
        SELECT n.id, n.name, ST_AsGeoJSON(n.geom)::json AS geometry,
               round(s.median_rent)::int AS median_rent,
               COALESCE(s.inventory, 0) AS inventory
        FROM neighborhoods n
        LEFT JOIN mv_neighborhood_stats s ON s.neighborhood_id = n.id
        ORDER BY n.name
        """
    ).fetchall()
    features = [
        {"type": "Feature", "id": nid, "geometry": geom,
         "properties": {"id": nid, "name": name,
                        "median_rent": mr, "inventory": inv}}
        for nid, name, geom, mr, inv in rows
    ]
    return {"type": "FeatureCollection", "features": features}
