"""SQL-first analytics. Percentiles via percentile_cont; the neighborhood
snapshot reads M1's mv_neighborhood_stats matview (refreshed post-scrape), all
other endpoints run direct aggregates over base tables for filter flexibility
and true cross-neighborhood percentiles (correct where a matview grouped by
neighborhood cannot aggregate). Active listing = delisted_at IS NULL."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row

from .. import comps
from ..config import settings
from ..scam.rules import COMP_CITYWIDE_MIN_SAMPLE, COMP_MIN_SAMPLE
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

# Rent-histogram axis ceiling (USD/mo). Real SF rents top out well below this;
# matches the stage-1 gate hard-reject bound (scam.rules.GATE_PRICE_MAX).
PRICE_CAP = 50000

# Market start honoring the Craigslist post date: LEAST skips NULLs, so this is
# min(posted_at, first_seen) when posted_at is set, else first_seen. For a repost
# group it's the earliest start across all members (groups.group_start) = true
# time on market; ungrouped rows fall back to their own start. Requires the
# groups LEFT JOIN (aliased g), present on every query that uses _START/_DOM.
_START = "COALESCE(g.group_start, LEAST(l.posted_at, l.first_seen))"

# Every repost-group rollup (group_start/repost_count/dtd/reposted_share/etc.)
# must partition by (repost_group_id, beds), not repost_group_id alone: the
# matcher only blocks a beds mismatch when both sides are known (repost.
# plausible_relist), so a NULL-beds row can still land in a group whose other
# members disagree on beds (Finding D2) -- raw beds (not the 5+ display
# bucket) keeps distinct physical units from blending. The CTE's partition
# column is aliased grp_beds (not beds) so it never collides with a bare,
# unqualified `beds` reference elsewhere in the same query (e.g.
# BEDS_BUCKET_SQL). IS NOT DISTINCT FROM (not =) so NULL-beds members still
# join their own NULL-beds partition instead of falling out of the LEFT JOIN.
# Append to every `ON g.repost_group_id = l.repost_group_id`.
_GROUP_JOIN = "g.grp_beds IS NOT DISTINCT FROM l.beds"
# days-on-market in whole days from the market start to delisted (or now, if active).
_DOM = f"extract(epoch from (coalesce(l.delisted_at, now()) - {_START})) / 86400.0"

# Outage-inflated delist guard (days-on-market correction). persist.lifecycle.
# sweep_absent only stamps delisted_at after settings.miss_limit consecutive
# absent scrape cycles at settings.scrape_interval_hours cadence — so a
# NORMALLY-detected delist has delisted_at trailing listings.last_seen (the
# last cycle the listing was observed present) by roughly that detection
# window (miss_limit * interval; ~6h at defaults) plus scheduler jitter. But
# the scraper is a single host process that can go down for hours; a listing
# actually removed early in an outage isn't stamped delisted_at until the
# scraper resumes, so delisted_at - last_seen balloons to the outage length
# and inflates dom (and time-to-delist) for that listing. Such rows have
# unreliable timing, not unreliable data, so exclude them (never fabricate a
# corrected timestamp) from AGGREGATE medians only — per-listing DOM on the
# detail page is a fact about that listing and is left alone.
#
# Threshold: 4x the normal detection window, floored at 24h so a shorter
# configured interval/miss_limit still leaves comfortable slack above jitter.
# Chosen to catch multi-hour+ outages while never excluding a normal delist.
_OUTAGE_GAP_HOURS = max(24, 4 * settings.miss_limit * settings.scrape_interval_hours)
NOT_OUTAGE_INFLATED_SQL = (
    f"l.delisted_at - l.last_seen <= interval '{_OUTAGE_GAP_HOURS} hours'"
)

# Single source of truth for listing visibility. delisted_at is the liveness
# column (NULL = on-market, non-NULL = archived); referenced by both listings()
# and listings_geo() so "active" has exactly one definition.
ACTIVE_SQL = "l.delisted_at IS NULL"
DELISTED_SQL = "l.delisted_at IS NOT NULL"

# Scam-suspect soft-hide (persist.hide_listings): orthogonal to delisted_at, so
# hidden rows are excluded from BOTH active and delisted/gone surfaces. Applied
# to every base-table read that surfaces or aggregates listings (inline as
# `hidden_at IS NULL`, or `l.hidden_at IS NULL` where the table is aliased).
#
# Defense-in-depth (D1): a live stage='llm' verdict in rejected_listings must
# never be servable even if hidden_at is somehow NULL (historically, a
# pre-advisory-lock dual-scraper race let an accept and a reject land for the
# same post -- see migration 0027). Factored as a function (not a bare string)
# so call sites scanning `listings` under a different alias -- or no alias, as
# in comps.deduped_comps_sql's bare FROM listings -- can still get the exact
# same predicate instead of drifting via copy-paste.
def _not_llm_rejected_sql(cl_post_id_expr: str) -> str:
    return (
        f"NOT EXISTS (SELECT 1 FROM rejected_listings r "
        f"WHERE r.cl_post_id = {cl_post_id_expr} AND r.stage = 'llm')"
    )


NOT_HIDDEN_SQL = f"l.hidden_at IS NULL AND {_not_llm_rejected_sql('l.cl_post_id')}"

# Signed % of the latest decrease; NULL for non-cut rows so they sort NULLS LAST.
_CUT_PCT = "CASE WHEN cu.price < cu.prev THEN (cu.price - cu.prev)::float / cu.prev END"

# Raw (non-alias) forms of the days_on_market/vs_market output columns —
# shared by _ROW_SELECT (as an alias) and _SORT_COLS (as a bare expression),
# so a sort-by-dom/vs_market id-resolution query (which selects only
# l.cl_post_id, no output aliases) orders identically to the final decorated
# row query. vs_market: a listing's price vs the median of its active
# neighborhood x beds comps (same basis as persist.comp_median's hood tier,
# min sample COMP_MIN_SAMPLE) — neutral displayed/sortable stat, not a filter.
_DOM_EXPR = f"round({_DOM})"
# COALESCE onto the citywide-by-beds tier (comps.citywide_beds_median_cte,
# joined as `city`) when the hood x beds bucket is too thin to trust (V1 comp
# fallback ladder) — same fallback the scam gate already uses
# (persist.comp_median), now wired into the display path so a thin hood no
# longer blanks the fair-price read outright.
_VS_MARKET_EXPR = "round((l.price / COALESCE(c.median, city.median) - 1)::numeric, 4)::float"

# Beds bucket for every ANALYTICS/DISPLAY beds-grouping: 0,1,2,3,4 verbatim;
# 5,6,7 (sparse) collapse into one "5+" bucket. Single source of truth for both
# the SQL grouping expression and its display label — frontend mirrors this
# contract exactly. NEVER applied to comps.py's median CTEs (hood/citywide beds
# medians feed the scam gate; pooling 5/6/7 there would change gate behavior)
# or the per-listing vs_market computation, which stay on raw beds.
BEDS_BUCKET_SQL = "LEAST(beds, 5)"


def beds_bucket_label(b: int) -> str:
    """Display label for a BEDS_BUCKET_SQL value: "5+" for the collapsed
    bucket (b == 5), else the plain integer."""
    return "5+" if b == 5 else str(b)


def beds_filter_sql(col: str = "beds") -> str:
    """WHERE-clause equality predicate for a caller-supplied `beds` filter
    param: mirrors BEDS_BUCKET_SQL so beds=5 matches the "5+" bucket
    (col >= 5) while 0-4 match exactly. Callers wrap this with the usual
    `%(beds)s::int IS NULL OR ...` null-passthrough."""
    return f"LEAST({col}, 5) = %(beds)s"

_SORT_COLS = {
    "price": "l.price",
    "beds": "l.beds",
    "sqft": "l.sqft",
    "posted": "l.posted_at",
    # dom/vs_market/price_cut are computed over the joined/CTE'd result set with
    # no supporting index, so these three do a full sort. Low priority: the
    # frontend default (state/listingsFilters.ts DEFAULT_SORT) is 'posted', a
    # plain indexed column — the expensive sorts only run on explicit user
    # opt-in (clicking a column header).
    "dom": _DOM_EXPR,
    "vs_market": _VS_MARKET_EXPR,
    "price_cut": _CUT_PCT,
}

# Budget explorer: neighborhoods below this active-listing count are demoted in
# the affordability ranking so a lone 1/1 = 100% hood can't top a well-sampled
# one. They still appear — just after the statistically meaningful markets.
BUDGET_MIN_SAMPLE = 5

# Day/week stat buckets (config.Settings.app_timezone): every timestamp column
# below is timestamptz, and the db has no session TZ set (defaults to UTC), so
# a plain date_trunc bucketed by UTC — SF evening activity (~4pm-midnight
# Pacific) landed in the NEXT UTC day, shifting daily/weekly charts up to ~8h
# from what a Bay Area renter calls "today". `AT TIME ZONE` on a timestamptz
# converts to local wall-clock before truncating; a named zone (not a fixed
# offset) keeps it DST-aware. Mirrored in migrations/0023_pacific_day_buckets
# .sql for the matviews (SQL can't import this) — keep both in sync.
APP_TZ = settings.app_timezone


def _day_bucket(col: str) -> str:
    """SQL fragment: `col` (timestamptz expression, incl. now()) truncated to
    its APP_TZ calendar day, returned as a plain date."""
    return f"date_trunc('day', {col} AT TIME ZONE '{APP_TZ}')::date"


def since_of(window: str | None) -> datetime | None:
    """Window param → cutoff timestamp; None (omitted) = all history."""
    if not window:
        return None
    return datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS[window])


# --- stats -----------------------------------------------------------------

def trends(conn: psycopg.Connection, hood: int | None, beds: int | None,
           since: datetime | None) -> dict:
    # Day-bucketed history (not an active-only snapshot — reposts legitimately
    # span many days, each a real observation), so collapse only same-day
    # repost-farm duplicates (comps.dedupe_units_sql with day riding through
    # as an extra grouping dimension) rather than the fixed ACTIVE_PRICED_SQL
    # basis: a later day's repost is a new data point, not a duplicate.
    day_expr = _day_bucket("first_seen")
    dedup_sql = comps.dedupe_units_sql(
        f"""price IS NOT NULL AND beds IS NOT NULL AND hidden_at IS NULL
          AND (%(hood)s::int IS NULL OR neighborhood_id = %(hood)s)
          AND (%(beds)s::int IS NULL OR {beds_filter_sql()})
          AND (%(since)s::timestamptz IS NULL OR first_seen >= %(since)s)""",
        extra_select=f"{day_expr} AS day", extra_group=day_expr,
    )
    rows = conn.execute(
        f"""
        SELECT {BEDS_BUCKET_SQL} AS beds, day,
               percentile_cont(0.25) WITHIN GROUP (ORDER BY price) AS p25,
               percentile_cont(0.50) WITHIN GROUP (ORDER BY price) AS median,
               percentile_cont(0.75) WITHIN GROUP (ORDER BY price) AS p75,
               count(*) AS n
        FROM ({dedup_sql}) deduped
        GROUP BY {BEDS_BUCKET_SQL}, day
        ORDER BY {BEDS_BUCKET_SQL}, day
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


# A median from fewer than this many active listings is noise, not a
# neighborhood statistic — mirrors the comps sample-honesty discipline
# (COMP_MIN_SAMPLE) applied here to the neighborhood snapshot.
NEIGHBORHOOD_MIN_SAMPLE = 3

# WoW must be gated on the size of EACH weekly bucket, not on total active
# inventory (a hood can carry plenty of standing inventory while this week and
# last week each saw only a single new listing — that delta is n=1 vs n=1
# noise regardless of how big `inventory` is). Same floor as
# NEIGHBORHOOD_MIN_SAMPLE, named separately since it gates a different
# quantity (new-listing count in a 7-day window, not standing inventory).
NEIGHBORHOOD_WOW_MIN_SAMPLE = 3

# WoW basis: mirrors trends()'s windowed-history convention (first_seen-gated,
# not restricted to currently-active rows — a listing later delisted still
# counts as "newly seen last week") but this is deliberately NOT the same
# population as mv_neighborhood_stats.median_rent (the STANDING active-
# inventory median). A true standing-median-as-of-last-week delta would need a
# point-in-time price lookup per listing (price_history joined at the
# snapshot instant, since listings.price is the current/latest observed
# price, not the price at any earlier instant) — not reconstructable from
# stored aggregates without a materially bigger query. So WoW here is the
# honest quantity the data actually supports: the week-over-week change in the
# median ASKING PRICE OF NEWLY-LISTED units, deduped onto the SAME
# repost-collapse basis as every other median in this codebase
# (comps.dedupe_units_sql), gated on the size of EACH weekly bucket. The
# API/UI label this accurately rather than implying it tracks the standing
# median beside it.
_WOW_IS_THIS_WEEK_SQL = "first_seen >= now() - interval '7 days'"


def neighborhood_stats(conn: psycopg.Connection) -> list[dict]:
    wow_dedup = comps.dedupe_units_sql(
        "price IS NOT NULL AND neighborhood_id IS NOT NULL AND hidden_at IS NULL"
        " AND first_seen >= now() - interval '14 days'",
        extra_select=f"({_WOW_IS_THIS_WEEK_SQL}) AS is_this_week",
        extra_group=_WOW_IS_THIS_WEEK_SQL,
    )
    rows = conn.execute(
        f"""
        WITH wow AS (
          SELECT neighborhood_id,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY price)
              FILTER (WHERE is_this_week) AS this_week,
            count(*) FILTER (WHERE is_this_week) AS n_this_week,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY price)
              FILTER (WHERE NOT is_this_week) AS last_week,
            count(*) FILTER (WHERE NOT is_this_week) AS n_last_week
          FROM ({wow_dedup}) units
          GROUP BY neighborhood_id
        )
        SELECT n.id, n.name,
               round(s.median_rent)::int AS median_rent,
               round(s.median_ppsf::numeric, 2)::float AS median_ppsf,
               s.inventory,
               CASE WHEN w.n_this_week >= %(wow_min)s AND w.n_last_week >= %(wow_min)s
                     AND w.last_week > 0
                 THEN round(((w.this_week - w.last_week) / w.last_week)::numeric, 4)::float
               END AS wow_change,
               COALESCE(w.n_this_week, 0)::int AS n_this_week,
               COALESCE(w.n_last_week, 0)::int AS n_last_week
        FROM mv_neighborhood_stats s
        JOIN neighborhoods n ON n.id = s.neighborhood_id
        LEFT JOIN wow w ON w.neighborhood_id = s.neighborhood_id
        ORDER BY n.name
        """,
        {"wow_min": NEIGHBORHOOD_WOW_MIN_SAMPLE},
    ).fetchall()
    return [
        {"neighborhood_id": nid, "name": name,
         "median_rent": mr if inv >= NEIGHBORHOOD_MIN_SAMPLE else None,
         "median_ppsf": pp if inv >= NEIGHBORHOOD_MIN_SAMPLE else None,
         "inventory": inv,
         "wow_change": wow,
         "n_this_week": n_this, "n_last_week": n_last}
        for nid, name, mr, pp, inv, wow, n_this, n_last in rows
    ]


def velocity(conn: psycopg.Connection, hood: int | None, beds: int | None,
             since: datetime | None) -> dict:
    row = conn.execute(
        f"""
        WITH groups AS (
          SELECT repost_group_id, beds AS grp_beds, min(LEAST(posted_at, first_seen)) AS group_start
          FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL
          GROUP BY 1, 2
        ),
        d AS (
          SELECT extract(epoch from (l.delisted_at - {_START})) / 86400.0 AS dom
          FROM listings l LEFT JOIN groups g
            ON g.repost_group_id = l.repost_group_id AND {_GROUP_JOIN}
          WHERE l.delisted_at IS NOT NULL AND l.hidden_at IS NULL
            AND {NOT_OUTAGE_INFLATED_SQL}
            AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
            AND (%(beds)s::int IS NULL OR {beds_filter_sql('l.beds')})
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


# One row per physical unit (comps.dedupe_units_sql) over the same windowed
# scope as before — a repost farm's dupes must not manufacture extra points in
# the histogram any more than in the gate's own median.
_DIST_SCOPE = f"""
    SELECT price FROM ({comps.dedupe_units_sql(
        "price IS NOT NULL AND hidden_at IS NULL"
        " AND (%(hood)s::int IS NULL OR neighborhood_id = %(hood)s)"
        f" AND (%(beds)s::int IS NULL OR {beds_filter_sql()})"
        " AND (%(since)s::timestamptz IS NULL OR first_seen >= %(since)s)"
    )}) deduped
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
    market universe = active listings with a price (matching the beds filter),
    ONE ROW PER PHYSICAL UNIT (comps.dedupe_units_sql) — a repost farm's dupes
    must not inflate the affordable count/share any more than the gate's own
    median."""
    p = {"max": max_price, "beds": beds}
    beds_filter = f"(%(beds)s::int IS NULL OR {beds_filter_sql()})"
    sqft_sql = ("percentile_cont(0.5) WITHIN GROUP (ORDER BY sqft) "
                "FILTER (WHERE sqft > 0) AS sqft")
    dedup_sql = comps.dedupe_units_sql(
        f"{comps.ACTIVE_PRICED_SQL} AND {beds_filter}", extra_select=sqft_sql)

    total, affordable, sqft_aff, sqft_all = conn.execute(
        f"""
        SELECT count(*),
               count(*) FILTER (WHERE price <= %(max)s),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY sqft)
                 FILTER (WHERE price <= %(max)s AND sqft IS NOT NULL),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY sqft)
                 FILTER (WHERE sqft IS NOT NULL)
        FROM ({dedup_sql}) deduped
        """,
        p,
    ).fetchone()

    # Per-neighborhood, most-affordable first (bar descends). Well-sampled
    # markets rank ahead of thin ones (BUDGET_MIN_SAMPLE), then by share, then by
    # raw affordable count so a big market outranks a 1/1 = 100% fluke.
    hoods = conn.execute(
        f"""
        SELECT n.id, n.name,
               count(*) FILTER (WHERE d.price <= %(max)s) AS affordable,
               count(*) AS total
        FROM ({dedup_sql}) d JOIN neighborhoods n ON n.id = d.neighborhood_id
        GROUP BY n.id, n.name
        ORDER BY (count(*) >= %(min_sample)s) DESC,
                 (count(*) FILTER (WHERE d.price <= %(max)s))::float / count(*) DESC,
                 count(*) FILTER (WHERE d.price <= %(max)s) DESC, n.name
        """,
        {**p, "min_sample": BUDGET_MIN_SAMPLE},
    ).fetchall()

    beds_mix_dedup = comps.dedupe_units_sql(
        f"{comps.ACTIVE_PRICED_SQL} AND beds IS NOT NULL AND {beds_filter}")
    beds_mix = conn.execute(
        f"""
        SELECT {BEDS_BUCKET_SQL} AS beds, count(*) FROM ({beds_mix_dedup}) deduped
        WHERE price <= %(max)s
        GROUP BY {BEDS_BUCKET_SQL} ORDER BY {BEDS_BUCKET_SQL}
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
    """Active AVAILABLE-UNITS beds mix + the headline median rent under the same
    hood/beds filter, ONE ROW PER PHYSICAL UNIT (comps.dedupe_units_sql) — a
    repost farm's dupes must not manufacture extra "available units" any more
    than extra comps in the gate's own median. median_rent is the true median
    of active prices (null when no priced rows) — the Dashboard KPI, not a mean
    of per-bed medians."""
    p = {"hood": hood, "beds": beds}
    hood_beds_filter = ("(%(hood)s::int IS NULL OR neighborhood_id = %(hood)s) "
                         f"AND (%(beds)s::int IS NULL OR {beds_filter_sql()})")
    # Beds mix doesn't require a price (an unpriced active listing is still an
    # available unit); the median below does, matching ACTIVE_PRICED_SQL.
    counts_dedup = comps.dedupe_units_sql(
        f"delisted_at IS NULL AND hidden_at IS NULL AND beds IS NOT NULL "
        f"AND {hood_beds_filter}")
    rows = conn.execute(
        f"""
        SELECT {BEDS_BUCKET_SQL} AS beds, count(*) FROM ({counts_dedup}) deduped
        GROUP BY {BEDS_BUCKET_SQL} ORDER BY {BEDS_BUCKET_SQL}
        """,
        p,
    ).fetchall()
    median_dedup = comps.deduped_comps_sql(hood_beds_filter)
    median = conn.execute(
        f"""
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY price)
        FROM ({median_dedup}) deduped
        """,
        p,
    ).fetchone()[0]
    return {"counts": [{"beds": b, "count": c} for b, c in rows],
            "median_rent": round(median) if median is not None else None}


def scam_rate(conn: psycopg.Connection, since: datetime | None) -> dict:
    rows = conn.execute(
        f"""
        WITH rej AS (
          SELECT {_day_bucket("rejected_at")} AS day,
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
          SELECT {_day_bucket("first_seen")} AS day, count(*) AS a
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


# Ranked reason codes for the "top scam patterns caught" panel. reason_code is
# a short category label (e.g. "below_market_scam"), never listing text --
# rejected_listings is content-free by design (DESIGN §6), so this is a plain
# GROUP BY with no exposure risk.
SCAM_REASONS_LIMIT = 8


def scam_reasons(conn: psycopg.Connection, since: datetime | None) -> dict:
    rows = conn.execute(
        """
        SELECT reason_code, count(*) AS n
        FROM rejected_listings
        WHERE (%(since)s::timestamptz IS NULL OR rejected_at >= %(since)s)
        GROUP BY 1
        ORDER BY n DESC, reason_code
        LIMIT %(limit)s
        """,
        {"since": since, "limit": SCAM_REASONS_LIMIT},
    ).fetchall()
    return {"reasons": [{"reason_code": r, "count": n} for r, n in rows]}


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
    ingest-reject audit copies of hard rule rejects other than below-market)
    are excluded from M2's cohort: those are rule-stage hard rejects with no
    per-row recheck signal to prove or disprove, so folding them in would just
    dilute the rate with an untested reason class. Their recheck outcomes
    still feed the hidden-recheck pass itself (persist.hidden_needing_recheck
    has no reason filter) -- this is that data's future hard-reject FP audit,
    just not folded into M2. ``below_market_scam`` is deliberately NOT
    quarantine-prefixed whether it fires at ingest or in the sweep (pipeline.py
    / regate.regate_below_market share the same unprefixed reason string), so
    it IS counted here regardless of which pass caught it -- the two are the
    same rule and should read as one false-positive-rate signal.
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
        f"""
        WITH reposts AS (
          SELECT {_day_bucket("first_seen")} AS day, count(*) AS reposts
          FROM (
            SELECT first_seen,
                   row_number() OVER (PARTITION BY repost_group_id, beds
                                      ORDER BY first_seen, cl_post_id) AS rn
            FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL
          ) r
          WHERE rn > 1 AND (%(since)s::timestamptz IS NULL OR first_seen >= %(since)s)
          GROUP BY 1
        ),
        cuts AS (
          SELECT {_day_bucket("observed_at")} AS day, count(*) AS price_cuts
          FROM (
            SELECT cl_post_id, observed_at, price,
                   lag(price) OVER (PARTITION BY cl_post_id
                                    ORDER BY observed_at, id) AS prev
            FROM price_history
          ) p
          JOIN listings l ON l.cl_post_id = p.cl_post_id AND l.hidden_at IS NULL
          WHERE p.prev IS NOT NULL AND p.price < p.prev
            AND (%(since)s::timestamptz IS NULL OR p.observed_at >= %(since)s)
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
          SELECT DISTINCT p.cl_post_id
          FROM (
            SELECT cl_post_id, observed_at, price,
                   lag(price) OVER (PARTITION BY cl_post_id
                                    ORDER BY observed_at, id) AS prev
            FROM price_history
          ) p
          JOIN listings l ON l.cl_post_id = p.cl_post_id AND l.hidden_at IS NULL
          WHERE p.prev IS NOT NULL AND p.price < p.prev
            AND (%(since)s::timestamptz IS NULL OR p.observed_at >= %(since)s)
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
# true time on market (matches _START).
_NEG_DTD_CTE = f"""
    WITH g AS (
      SELECT repost_group_id, beds AS grp_beds, min(LEAST(posted_at, first_seen)) AS gs
      FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL GROUP BY 1, 2
    ),
    d AS (
      SELECT l.neighborhood_id, l.beds,
             extract(epoch from (l.delisted_at
               - COALESCE(g.gs, LEAST(l.posted_at, l.first_seen)))) / 86400.0 AS dtd
      FROM listings l LEFT JOIN g
        ON g.repost_group_id = l.repost_group_id AND {_GROUP_JOIN}
      WHERE l.delisted_at IS NOT NULL AND l.hidden_at IS NULL
        AND l.delisted_at >= now() - interval '90 days'
        AND {NOT_OUTAGE_INFLATED_SQL}
        AND l.beds IS NOT NULL
        AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
        AND (%(beds)s::int IS NULL OR {beds_filter_sql('l.beds')})
    )
"""

# Cut-depth histogram edges (magnitude of the net cut, as fractions). Right-open
# bins; the last is unbounded above.
_CUT_DEPTH_EDGES = [0.02, 0.05, 0.10, 0.15]


def negotiation(conn: psycopg.Connection, hood: int | None,
                beds: int | None) -> dict:
    """Negotiation-intelligence dashboard, honoring optional hood/beds filters:
    time-to-delist by beds and by hood, days-to-first-cut, cut-depth histogram,
    and the biggest active cuts.

    by_beds and by_hood read the same `d` row set (_NEG_DTD_CTE, beds-scoped
    per D2), just grouped differently, so they fold into ONE GROUPING SETS pass
    (mirrors market()): the (beds) set demuxes to by_beds, the (neighborhood_id,
    name) set to by_hood, keyed on which grouping column survived per row.
    days_to_first_cut and cut_depth both derive from a per-listing
    price_history span (first/last price, sample count) -- one scan of
    price_history + one join to listings covers both. biggest_active_cuts
    returns a row list rather than an aggregate, so it stays its own query:
    5 round trips -> 3."""
    p = {"hood": hood, "beds": beds}

    with conn.cursor(row_factory=dict_row) as cur:
        dtd_rows = cur.execute(
            _NEG_DTD_CTE + f"""
            SELECT {BEDS_BUCKET_SQL} AS beds_bucket, d.neighborhood_id AS hood_id,
                   nb.name AS hood_name,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY dtd) AS median_days,
                   count(*) AS n
            FROM d LEFT JOIN neighborhoods nb ON nb.id = d.neighborhood_id
            GROUP BY GROUPING SETS (({BEDS_BUCKET_SQL}), (d.neighborhood_id, nb.name))
            ORDER BY beds_bucket, hood_name
            """, p).fetchall()
    by_beds = [
        {"beds": r["beds_bucket"],
         "median_days": round(r["median_days"], 1) if r["median_days"] is not None else None,
         "n": r["n"]}
        for r in dtd_rows if r["beds_bucket"] is not None
    ]
    by_hood = [
        {"neighborhood_id": r["hood_id"], "name": r["hood_name"],
         "median_days": round(r["median_days"], 1) if r["median_days"] is not None else None,
         "n": r["n"]}
        for r in dtd_rows if r["hood_id"] is not None
    ]

    # days_to_first_cut: days from market start to the FIRST observed price
    # decrease, per listing. cut_depth: histogram of the NET cut magnitude
    # (-total_cut_pct) over listings with an overall decrease. Both start from
    # the same per-listing price_history span, so `ph` is scanned once and
    # joined to listings once for both.
    filters = " ,".join(
        f"count(*) FILTER (WHERE mag >= {lo} AND mag < {hi})"
        for lo, hi in zip([0.0] + _CUT_DEPTH_EDGES, _CUT_DEPTH_EDGES + [1e9])
    )
    fc_med, fc_n, *depth_counts = conn.execute(
        f"""
        WITH g AS (
          SELECT repost_group_id, beds AS grp_beds, min(LEAST(posted_at, first_seen)) AS gs
          FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL GROUP BY 1, 2
        ),
        ph AS (
          SELECT cl_post_id,
                 (array_agg(price ORDER BY observed_at, id))[1] AS first_price,
                 (array_agg(price ORDER BY observed_at DESC, id DESC))[1] AS last_price,
                 count(*) AS n,
                 min(observed_at) FILTER (WHERE price < prev) AS first_cut_at
          FROM (
            SELECT cl_post_id, price, observed_at, id,
                   lag(price) OVER (PARTITION BY cl_post_id
                                    ORDER BY observed_at, id) AS prev
            FROM price_history
          ) c
          GROUP BY cl_post_id
        ),
        scoped AS (
          SELECT ph.first_cut_at,
                 extract(epoch from (ph.first_cut_at
                   - COALESCE(g.gs, LEAST(l.posted_at, l.first_seen)))) / 86400.0 AS days,
                 CASE WHEN ph.n >= 2 AND ph.last_price < ph.first_price
                      THEN -(ph.last_price - ph.first_price)::float / ph.first_price
                 END AS mag
          FROM listings l
          JOIN ph ON ph.cl_post_id = l.cl_post_id
          LEFT JOIN g ON g.repost_group_id = l.repost_group_id AND {_GROUP_JOIN}
          WHERE l.hidden_at IS NULL
            AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
            AND (%(beds)s::int IS NULL OR {beds_filter_sql('l.beds')})
        )
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY days)
                 FILTER (WHERE first_cut_at IS NOT NULL),
               count(*) FILTER (WHERE first_cut_at IS NOT NULL),
               {filters}
        FROM scoped
        """, p).fetchone()
    days_to_first_cut = {
        "median_days": round(fc_med, 1) if fc_med is not None else None,
        "n": fc_n,
    }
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
            f"""
            WITH g AS (
              SELECT repost_group_id, beds AS grp_beds, min(LEAST(posted_at, first_seen)) AS gs
              FROM listings WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL GROUP BY 1, 2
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
            LEFT JOIN g ON g.repost_group_id = l.repost_group_id AND {_GROUP_JOIN}
            WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL
              AND t.n >= 2 AND t.last_price < t.first_price
              AND (%(hood)s::int IS NULL OR l.neighborhood_id = %(hood)s)
              AND (%(beds)s::int IS NULL OR {beds_filter_sql('l.beds')})
            ORDER BY cut_pct ASC, l.cl_post_id
            LIMIT 10
            """, p).fetchall()
    ]

    return {
        "time_to_delist": {"by_beds": by_beds, "by_hood": by_hood},
        "days_to_first_cut": days_to_first_cut,
        "cut_depth": cut_depth,
        "biggest_active_cuts": biggest_active_cuts,
    }


# --- listings --------------------------------------------------------------

# Set-wise CTEs joined once per row (no N+1):
#   comps — active hood x beds comp medians (>= COMP_MIN_SAMPLE) for vs_market
#           (neutral displayed/sortable stat).
#   groups — per (repost_group_id, beds): total members (repost_count) and the
#           earliest market start (group_start = min(posted_at, first_seen)
#           across members = true time on market). Beds-partitioned so a
#           mixed-beds group (matcher-era NULL-beds bridge, see _GROUP_JOIN)
#           never blends two physical units' rollups. Counts ALL members incl.
#           delisted ones — renters care about total repost churn.
#   cuts  — each listing's MOST RECENT price change (price <> previous observed
#           price). A decrease surfaces as price_cut; a raise/no-change yields
#           NULL cut fields. lag() compares to the prior row, whose price equals
#           the last distinct price (consecutive equals collapse), so it is the
#           true previous price.
#   ph    — per-listing price span: earliest->latest observed price + sample
#           count, for final/initial price and the whole-lifecycle total_cut_pct.
#   city  — the citywide-by-beds fallback tier (comps.citywide_beds_median_cte),
#           joined alongside comps/hood: COALESCE'd in wherever the hood bucket
#           is too thin (V1 comp fallback ladder — see _VS_MARKET_EXPR).
#
# cuts/ph both run a full pass over price_history (LAG window / array_agg).
# listings() below needs cuts (only) unscoped for its filter/sort stage
# (has_price_cut, sort=price_cut) but ph never feeds a filter or sort — so its
# id-resolution query drops ph, and once the page's ids are known, both cuts
# and ph get re-scoped to that small id set (`where` param) for row decoration,
# instead of re-running either pass over the whole table.
_COMPS_CTE = f"comps AS ({comps.hood_beds_median_cte('comp_min')})"
_CITY_CTE = f"city AS ({comps.citywide_beds_median_cte('city_min')})"

_GROUPS_CTE = """
    groups AS (
      SELECT repost_group_id, beds AS grp_beds, count(*) AS repost_count,
             min(LEAST(posted_at, first_seen)) AS group_start
      FROM listings
      WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL
      GROUP BY repost_group_id, beds
    )"""


def _cuts_cte(where: str = "") -> str:
    return f"""
    cuts AS (
      SELECT DISTINCT ON (cl_post_id)
             cl_post_id, price, prev, observed_at
      FROM (
        SELECT cl_post_id, price, observed_at, id,
               lag(price) OVER (PARTITION BY cl_post_id
                                ORDER BY observed_at, id) AS prev
        FROM price_history{where}
      ) t
      WHERE prev IS NOT NULL AND price <> prev
      ORDER BY cl_post_id, observed_at DESC, id DESC
    )"""


def _ph_cte(where: str = "") -> str:
    return f"""
    ph AS (
      SELECT cl_post_id,
             (array_agg(price ORDER BY observed_at, id))[1] AS first_price,
             (array_agg(price ORDER BY observed_at DESC, id DESC))[1] AS last_price,
             count(*) AS n
      FROM price_history{where} GROUP BY cl_post_id
    )"""


# Full-table CTEs — used by listing_detail (single row: scoping wouldn't help).
_CTES = f"WITH {_COMPS_CTE}, {_CITY_CTE}, {_GROUPS_CTE}, {_cuts_cte()}, {_ph_cte()}"

# Filter/sort-stage CTEs for listings(): comps/city/cuts are each a full-table
# pass (comps/city aggregate every listing; cuts is a DISTINCT ON + lag() OVER
# scan of price_history, the fastest-growing table) — so unlike groups (a
# cheap GROUP BY needed by every request for the reposted filter/dom sort),
# they're pulled in ONLY when a filter or sort that actually reads them is
# requested (has_price_cut/sort=price_cut → cuts; sort=vs_market → comps+city).
# The default page load (sort=posted, no cut/comp filter) skips all three. ph
# feeds neither WHERE nor ORDER BY — never included here.
def _filter_ctes(needs_comp: bool, needs_cuts: bool) -> str:
    parts = ([_COMPS_CTE, _CITY_CTE] if needs_comp else []) + [_GROUPS_CTE]
    if needs_cuts:
        parts.append(_cuts_cte())
    return "WITH " + ", ".join(parts)


def _filter_joins(needs_comp: bool, needs_cuts: bool) -> str:
    comp_joins = (
        "LEFT JOIN comps c ON c.neighborhood_id = l.neighborhood_id AND c.beds = l.beds\n"
        "    LEFT JOIN city ON city.beds = l.beds\n"
    ) if needs_comp else ""
    cuts_join = ("LEFT JOIN cuts cu ON cu.cl_post_id = l.cl_post_id\n    "
                 if needs_cuts else "")
    return f"""
    FROM listings l
    {comp_joins}{cuts_join}LEFT JOIN groups g ON g.repost_group_id = l.repost_group_id AND {_GROUP_JOIN}
"""


def _page_ctes(id_param: str) -> str:
    """Row-decoration CTEs for listings(): cuts/ph re-scoped to the already-
    resolved page's cl_post_ids, so their price_history passes cost O(page
    size), not O(price_history)."""
    where = f" WHERE cl_post_id = ANY(%({id_param})s)"
    return (f"WITH {_COMPS_CTE}, {_CITY_CTE}, {_GROUPS_CTE}, "
            f"{_cuts_cte(where)}, {_ph_cte(where)}")


# Shared joins for the list/detail row projection. Requires _CTES or
# _page_ctes (same CTE names: comps/city/groups/cuts/ph).
_ROW_JOINS = f"""
    FROM listings l
    LEFT JOIN neighborhoods n ON n.id = l.neighborhood_id
    LEFT JOIN comps c ON c.neighborhood_id = l.neighborhood_id AND c.beds = l.beds
    LEFT JOIN city ON city.beds = l.beds
    LEFT JOIN cuts cu ON cu.cl_post_id = l.cl_post_id
    LEFT JOIN groups g ON g.repost_group_id = l.repost_group_id AND {_GROUP_JOIN}
    LEFT JOIN ph ON ph.cl_post_id = l.cl_post_id
"""

# Whole-lifecycle net price change, rounded — the Listing.total_cut_pct value.
_TOTAL_CUT_PCT = ("CASE WHEN ph.n >= 2 THEN round((ph.last_price - ph.first_price)"
                  "::numeric / ph.first_price, 4)::float END")


# Shared row projection (list + detail): every column carries an explicit
# alias and _row()/_detail_row() read by name (dict_row cursor) — no
# positional decoding, so inserting/reordering a column here can't silently
# shift a downstream reader. Requires _ROW_JOINS.
_ROW_SELECT = f"""
    SELECT l.cl_post_id AS cl_post_id, l.title AS title, l.price AS price,
           l.beds AS beds, l.baths::float AS baths, l.sqft AS sqft,
           n.name AS neighborhood, l.posted_at AS posted_at,
           l.first_seen AS first_seen,
           {_DOM_EXPR}::int AS days_on_market, l.url AS url,
           l.concessions AS concessions,
           {_VS_MARKET_EXPR} AS vs_market,
           COALESCE(c.n, city.n)::int AS comp_count,
           CASE WHEN cu.price < cu.prev THEN cu.price - cu.prev END AS cut_amount,
           round({_CUT_PCT}::numeric, 4)::float AS cut_pct,
           CASE WHEN cu.price < cu.prev THEN cu.observed_at END AS cut_since,
           COALESCE(g.repost_count, 1)::int AS repost_count,
           {_START} AS group_first_seen,
           l.attrs AS attrs, l.delisted_at AS delisted_at,
           {_TOTAL_CUT_PCT} AS total_cut_pct,
           (COALESCE(c.n, city.n) IS NULL
             OR COALESCE(c.min_price, city.min_price)
                = COALESCE(c.max_price, city.max_price)) AS comps_degenerate,
           (c.n IS NULL AND city.n IS NOT NULL) AS vs_market_citywide
    {_ROW_JOINS}
"""


def _row(r: dict) -> dict:
    """Map a _ROW_SELECT dict_row to the bulk Listing shape (no title/url —
    see schemas.Listing). final_price/total_cut_pct are surfaced only for
    delisted rows (a "final" price is meaningless while active); delisted_at
    is the raw column (null on actives)."""
    delisted = r["delisted_at"]
    return {
        "cl_post_id": r["cl_post_id"], "price": r["price"], "beds": r["beds"],
        "baths": r["baths"], "sqft": r["sqft"], "neighborhood": r["neighborhood"],
        "posted_at": r["posted_at"], "first_seen": r["first_seen"],
        "days_on_market": r["days_on_market"],
        "concessions": r["concessions"], "vs_market": r["vs_market"],
        "comp_count": r["comp_count"] if r["vs_market"] is not None else None,
        # Low-confidence caveat for vs_market: thin (< COMP_MIN_SAMPLE, comp_count
        # None) OR zero price spread (a vs-market rank over one price point is
        # meaningless even though the number still computes).
        "comps_degenerate": r["comps_degenerate"],
        # True when the hood x beds bucket was too thin and vs_market/comp_count
        # fell back to the citywide-by-beds tier (V1 comp fallback ladder) — the
        # UI must label this read as a wider, neighborhood-blind comparison.
        "vs_market_citywide": bool(r["vs_market_citywide"]),
        "price_cut": ({"amount": r["cut_amount"], "pct": r["cut_pct"], "since": r["cut_since"]}
                      if r["cut_amount"] is not None else None),
        "repost_count": r["repost_count"], "group_first_seen": r["group_first_seen"],
        "amenities": _amenities(r["attrs"]),
        "delisted_at": delisted,
        "final_price": r["price"] if delisted is not None else None,
        "total_cut_pct": r["total_cut_pct"] if delisted is not None else None,
    }


def _detail_row(r: dict) -> dict:
    """_row() plus title/url — the single-listing detail shape (schemas.
    ListingDetail). Only the detail endpoint may surface these."""
    return {**_row(r), "title": r["title"], "url": r["url"]}


def listings(conn: psycopg.Connection, *, hood: int | None, beds: int | None,
             min_price: int | None, max_price: int | None, min_sqft: int | None,
             has_concession: bool | None,
             has_price_cut: bool | None,
             first_seen_hours: int | None, min_dom: int | None,
             reposted: bool | None, pets: str | None,
             laundry_in_unit: bool | None, parking: bool | None,
             housing_type: str | None, sort: str | None,
             status: str = "active",
             page: int, page_size: int = 25) -> dict:
    # Hidden = scam-suspect soft-hide; excluded from every status (incl. 'all').
    where = [NOT_HIDDEN_SQL]
    params = {"comp_min": COMP_MIN_SAMPLE, "city_min": COMP_CITYWIDE_MIN_SAMPLE}
    if hood is not None:
        where.append("l.neighborhood_id = %(hood)s"); params["hood"] = hood
    if beds is not None:
        where.append(beds_filter_sql("l.beds")); params["beds"] = beds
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
    # Active-only recency windows; meaningless on frozen delisted rows, so they
    # are IGNORED when status=delisted (documented contract).
    if status != "delisted":
        if first_seen_hours is not None:
            where.append("l.first_seen >= now() - make_interval(hours => %(fsh)s)")
            params["fsh"] = first_seen_hours
        if min_dom is not None:
            # Stale-listing filter: long-listed actives are more negotiable.
            # Restrict to active (frozen DOM on delisted rows doesn't reflect
            # current staleness) and match the displayed rounded
            # days_on_market at the boundary.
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
    clause = " AND ".join(where)

    default_order = ("l.delisted_at DESC" if status == "delisted"
                     else "l.first_seen DESC")
    sort_key = sort[1:] if sort and sort.startswith("-") else sort
    if sort:
        desc = sort.startswith("-")
        col = _SORT_COLS[sort_key]
        order = f"{col} {'DESC' if desc else 'ASC'} NULLS LAST"
    else:
        order = default_order

    # comps/city/cuts are full-table scans (see _filter_ctes) — only pulled
    # into the count + id-resolution passes when a filter or sort actually
    # reads them; ph never feeds either, so it's dropped from both regardless.
    needs_cuts = bool(has_price_cut) or sort_key == "price_cut"
    needs_comp = sort_key == "vs_market"
    filter_ctes = _filter_ctes(needs_comp, needs_cuts)
    filter_joins = _filter_joins(needs_comp, needs_cuts)

    total = conn.execute(
        f"{filter_ctes} SELECT count(*) {filter_joins} WHERE {clause}",
        params,
    ).fetchone()[0]

    params |= {"limit": page_size, "offset": (page - 1) * page_size}
    page_ids = [r[0] for r in conn.execute(
        f"""
        {filter_ctes}
        SELECT l.cl_post_id
        {filter_joins}
        WHERE {clause}
        ORDER BY {order}, l.cl_post_id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()]

    rows = []
    if page_ids:
        # Row decoration for exactly this page: cuts/ph re-scoped to page_ids
        # (see _page_ctes) so their price_history passes run over ~page_size
        # rows, not the whole table.
        with conn.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(
                f"""
                {_page_ctes('page_ids')}
                {_ROW_SELECT}
                WHERE l.cl_post_id = ANY(%(page_ids)s)
                ORDER BY {order}, l.cl_post_id
                """,
                {**params, "page_ids": page_ids},
            ).fetchall()
    return {"data": [_row(r) for r in rows], "page": page, "total": total}


# --- listing detail --------------------------------------------------------

def listing_detail(conn: psycopg.Connection, cl_post_id: int) -> dict | None:
    """Per-listing intelligence for active OR delisted listings. None → 404
    (unknown or rejected ids are never in `listings`)."""
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            f"{_CTES} {_ROW_SELECT} WHERE l.cl_post_id = %(pid)s AND {NOT_HIDDEN_SQL}",
            {"pid": cl_post_id, "comp_min": COMP_MIN_SAMPLE,
             "city_min": COMP_CITYWIDE_MIN_SAMPLE},
        ).fetchone()
    if row is None:  # unknown, rejected, or hidden
        return None
    listing = _detail_row(row)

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
        "repost_group": _repost_group(conn, gid, beds, cl_post_id),
        "lifecycle": {
            "posted_at": posted_at, "first_seen": first_seen,
            "last_seen": last_seen, "delisted_at": delisted_at,
            "days_on_market": listing["days_on_market"], "status": status,
        },
        "post_mortem": post_mortem,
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
    should caveat it.

    V1 comp fallback ladder: when the hood x beds bucket is too thin, fall
    back to the citywide-by-beds tier (comps.citywide_beds_median_cte — the
    SAME fallback the scam gate already trusts, persist.comp_median) instead
    of going straight to "not enough data". That tier is median-only (no
    p25/p75/percentile — a citywide IQR isn't a meaningful per-listing rank),
    so is_citywide=True results carry n/median/degenerate but null IQR/
    percentile; the UI labels this read as a wider, neighborhood-blind
    comparison rather than rendering the full rank band. Only when even the
    citywide bucket is too thin does this fall through to the honest
    "not enough comps at all" state (median None, degenerate True)."""
    if hood is None or beds is None:
        return {"n": 0, "median": None, "p25": None, "p75": None,
                "percentile": None, "degenerate": True, "is_citywide": False}
    dedup_sql = comps.deduped_comps_sql(
        "neighborhood_id = %(hood)s AND beds = %(beds)s AND "
        f"{_not_llm_rejected_sql('listings.cl_post_id')}")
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
    if n >= COMP_MIN_SAMPLE:
        return {
            "n": n, "median": round(median), "p25": round(p25), "p75": round(p75),
            "percentile": round(pct, 4) if pct is not None and price is not None
            else None,
            "degenerate": lo == hi, "is_citywide": False,
        }
    city = conn.execute(
        f"WITH city AS ({comps.citywide_beds_median_cte('city_min')}) "
        "SELECT median, n, min_price, max_price FROM city WHERE beds = %(beds)s",
        {"beds": beds, "city_min": COMP_CITYWIDE_MIN_SAMPLE},
    ).fetchone()
    if city is not None:
        c_median, c_n, c_lo, c_hi = city
        return {"n": c_n, "median": round(c_median), "p25": None, "p75": None,
                "percentile": None, "degenerate": c_lo == c_hi, "is_citywide": True}
    return {"n": n, "median": None, "p25": None, "p75": None,
            "percentile": None, "degenerate": True, "is_citywide": False}


def _repost_group(conn: psycopg.Connection, gid, beds: int | None,
                  self_id: int) -> dict | None:
    """Repost cohort (active + delisted members), earliest first. group_first_seen
    is the group's true market start (min LEAST(posted_at, first_seen)). Scoped
    to self's own beds (IS NOT DISTINCT FROM) so a mixed-beds group never shows
    a different physical unit's members alongside this listing's (Finding D2)."""
    if gid is None:
        return None
    rows = conn.execute(
        f"""
        SELECT l.cl_post_id, l.title, l.price, l.first_seen, l.delisted_at,
               min(LEAST(l.posted_at, l.first_seen)) OVER () AS group_start,
               count(*) OVER () AS total
        FROM listings l
        WHERE l.repost_group_id = %s AND l.beds IS NOT DISTINCT FROM %s
          AND {NOT_HIDDEN_SQL}
        -- Deterministic across reloads: a bulk scrape can stamp many members the
        -- same first_seen, so cl_post_id is the required tiebreaker.
        ORDER BY l.first_seen ASC, l.cl_post_id ASC
        """,
        (gid, beds),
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
        where.append(beds_filter_sql("l.beds")); params["beds"] = beds
    if min_price is not None:
        where.append("l.price >= %(min_price)s"); params["min_price"] = min_price
    if max_price is not None:
        where.append("l.price <= %(max_price)s"); params["max_price"] = max_price
    rows = conn.execute(
        f"""
        SELECT l.cl_post_id,
               round(l.lat::numeric, 3) AS lat, round(l.lng::numeric, 3) AS lng,
               l.price, l.beds
        FROM listings l
        WHERE {" AND ".join(where)}
        ORDER BY l.cl_post_id
        """,
        params,
    ).fetchall()
    # Served coords rounded to 3dp (~110m) for privacy; full precision stays in storage
    # for neighborhoods.resolve() / repost.geohash(), which query lat/lng directly.
    # No title/url: this is a bulk feed of the whole active inventory, and
    # republishing scraped CL titles/links in bulk is the litigation-risk
    # pattern (3Taps/Radpad) — markers link to our own /listing/:id instead.
    return [
        {"cl_post_id": r[0], "lat": float(r[1]), "lng": float(r[2]), "price": r[3],
         "beds": r[4]}
        for r in rows
    ]


def concession_stats(conn: psycopg.Connection) -> dict:
    """Concession rate over active listings, ONE ROW PER PHYSICAL UNIT
    (comps.dedupe_units_sql) — a repost farm's dupes must not inflate the
    concession count/rate any more than any other rate in this file. A unit
    counts as "with concession" if ANY repost in its group carries one
    (bool_or)."""
    dedup_sql = comps.dedupe_units_sql(
        "delisted_at IS NULL AND hidden_at IS NULL",
        extra_select="bool_or(cardinality(concessions) > 0) AS has_concession")
    tot, wc = conn.execute(
        f"""
        SELECT count(*), count(*) FILTER (WHERE has_concession)
        FROM ({dedup_sql}) deduped
        """
    ).fetchone()
    rows = conn.execute(
        f"""
        SELECT n.id, n.name, count(*) AS total,
               count(*) FILTER (WHERE d.has_concession) AS wc
        FROM ({dedup_sql}) d
        JOIN neighborhoods n ON n.id = d.neighborhood_id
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
              SELECT repost_group_id, beds AS grp_beds, count(*) AS rc FROM listings
              WHERE repost_group_id IS NOT NULL AND hidden_at IS NULL GROUP BY 1, 2
            )
            SELECT
              GROUPING({BEDS_BUCKET_SQL}) AS rolled_up, {BEDS_BUCKET_SQL} AS bucket,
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
            LEFT JOIN g ON g.repost_group_id = l.repost_group_id AND {_GROUP_JOIN}
            WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL
            GROUP BY GROUPING SETS ((), ({BEDS_BUCKET_SQL}))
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
        {"beds": r["bucket"], "label": beds_bucket_label(r["bucket"]),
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
            f"""
            WITH today AS (
              SELECT {_day_bucket("now()")} AS d
            ),
            days AS (
              SELECT generate_series(t.d - 13, t.d, interval '1 day')::date AS day
              FROM today t
            ),
            new AS (
              -- >= 15d is a coarse pre-filter (superset of the 14-day Pacific
              -- window); the `days` join is what enforces the exact boundary.
              SELECT {_day_bucket("first_seen")} AS day, count(*) AS c FROM listings
              WHERE first_seen >= now() - interval '15 days' AND hidden_at IS NULL
              GROUP BY 1
            ),
            del AS (
              SELECT {_day_bucket("delisted_at")} AS day, count(*) AS c FROM listings
              WHERE delisted_at >= now() - interval '15 days' AND hidden_at IS NULL
              GROUP BY 1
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
               parse_errors, llm_failopen, error, matviews_refreshed
        FROM scrape_runs ORDER BY started_at DESC, id DESC LIMIT 1
        """
    ).fetchone()
    if row is None:
        return None
    keys = ("id", "started_at", "finished_at", "status", "pages_fetched",
            "new_count", "delisted_count", "rejected_rule", "rejected_regate",
            "rejected_llm", "parse_errors", "llm_failopen", "error",
            "matviews_refreshed")
    out = dict(zip(keys, row))
    # Stale = a dead scraper: the run's reference time (finished_at, or
    # started_at while still 'running') is older than 2x the scheduled
    # interval, i.e. at least one cycle was silently missed.
    reference = out["finished_at"] or out["started_at"]
    threshold = timedelta(hours=2 * settings.scrape_interval_hours)
    out["stale"] = (datetime.now(timezone.utc) - reference) > threshold
    # Snapshot stale = a different failure mode: the scraper is healthy but its
    # post-write matview refresh failed (pipeline.py's _try_refresh_matviews
    # swallows that error so the cycle still completes) -- the dashboard's
    # neighborhood snapshot / trend charts then serve the previous cycle's
    # numbers despite a healthy-looking run. None (not attempted, e.g. an
    # errored/blocked cycle) is not treated as stale here -- run status
    # already surfaces that case.
    out["snapshot_stale"] = out["matviews_refreshed"] is False
    # Config passthrough so the frontend footer can render the true cadence
    # instead of a hardcoded literal that would lie if this env var is overridden.
    out["scrape_interval_hours"] = settings.scrape_interval_hours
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
