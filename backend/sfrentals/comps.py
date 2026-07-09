"""THE definition of the comp set: active, priced, not soft-hidden listings,
collapsed one-row-per-repost-group (``deduped_comps_sql``), and the
(neighborhood_id, beds)-bucketed median rent over it. The ingest gate
(persist.comp_median, persist.regate_below_market), the sweep re-review
(sweep._band_candidates), and the display layer (api.queries listings/detail)
all judge listings against this same median — spelling it out independently
at each site let the gate and the display drift apart. Every site must build
its SQL from these fragments instead of re-spelling the predicate.
"""
from __future__ import annotations

# The comp set every median in this codebase is computed over: on-market
# (delisted_at IS NULL), not soft-hidden (hidden_at IS NULL), has a price.
# Bare — no table alias — every call site selects straight FROM listings.
ACTIVE_PRICED_SQL = "delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL"

MEDIAN_PRICE_SQL = "percentile_cont(0.5) WITHIN GROUP (ORDER BY price)"


def dedupe_units_sql(where: str, extra_select: str = "", extra_group: str = "") -> str:
    """THE repost-group collapse, ONE ROW PER PHYSICAL UNIT: a repost farm
    posting the same unit N times must not manufacture N comps (or N headline
    data points), so rows sharing a repost_group_id collapse to a single
    representative priced at their group's OWN median (a farm's own dupes
    can't drag their group's price below what a single post of theirs would
    have shown). A NULL repost_group_id (no detected repost) counts on its
    own, keyed by cl_post_id. neighborhood_id/beds ride along in the GROUP BY
    — constant across a group since reposts are the same physical unit — so
    callers can still bucket by them.

    Generic over ``where`` (unlike ``deduped_comps_sql``, not pinned to
    ACTIVE_PRICED_SQL) so callers whose scope legitimately differs — a
    windowed/historical surface, or one that doesn't require a price — collapse
    reposts on their OWN predicate instead of duplicating this GROUP BY under a
    subtly different shape. ``extra_select``/``extra_group`` let a caller ride
    an extra dimension through the collapse (e.g. a day bucket, for a surface
    where a later repost is a new observation, not a duplicate) — pass a raw
    (non-aggregate) expression in both, an aggregate expression in
    ``extra_select`` alone."""
    return f"""SELECT COALESCE(repost_group_id::text, cl_post_id::text) AS comp_key,
                 neighborhood_id, beds{', ' + extra_select if extra_select else ''},
                 {MEDIAN_PRICE_SQL} AS price
          FROM listings
          WHERE {where}
          GROUP BY comp_key, neighborhood_id, beds{', ' + extra_group if extra_group else ''}"""


def deduped_comps_sql(extra_where: str = "") -> str:
    """Base comp relation over ACTIVE_PRICED_SQL — see ``dedupe_units_sql`` for
    the collapse itself. ``extra_where`` narrows the underlying listings scan
    (e.g. a specific beds/neighborhood) before the collapse."""
    where = ACTIVE_PRICED_SQL if not extra_where else f"{ACTIVE_PRICED_SQL} AND {extra_where}"
    return dedupe_units_sql(where)


def hood_beds_median_cte(min_sample_param: str) -> str:
    """CTE body: comp set grouped by (neighborhood_id, beds), with median, n, and
    min/max price (so a caller can flag a zero-spread bucket — all comps at one
    price — without a second scan), thinned to buckets with
    >= %(min_sample_param)s DISTINCT-GROUP comps (built over
    ``deduped_comps_sql`` — see there for why repost groups collapse first).
    Used by the gate's regate pass, the sweep's hood band, and the display
    layer's vs_market/comps_degenerate — the one grouped-median query all
    three must share."""
    return f"""SELECT neighborhood_id, beds,
                 {MEDIAN_PRICE_SQL} AS median,
                 count(*) AS n,
                 min(price) AS min_price, max(price) AS max_price
          FROM ({deduped_comps_sql()}) deduped
          WHERE neighborhood_id IS NOT NULL AND beds IS NOT NULL
          GROUP BY neighborhood_id, beds
          HAVING count(*) >= %({min_sample_param})s"""


def citywide_beds_median_cte(min_sample_param: str) -> str:
    """CTE body: the thin-hood fallback tier — comp set grouped by beds only
    (no neighborhood_id), same deduped basis and median expression as
    ``hood_beds_median_cte`` (n/min_price/max_price included for the same
    reason: callers that display this tier need sample size and spread, not
    just the median) so the two tiers sit on the same basis."""
    return f"""SELECT beds,
                 {MEDIAN_PRICE_SQL} AS median,
                 count(*) AS n,
                 min(price) AS min_price, max(price) AS max_price
          FROM ({deduped_comps_sql()}) deduped
          WHERE beds IS NOT NULL
          GROUP BY beds
          HAVING count(*) >= %({min_sample_param})s"""


def _trimmed_bucket_sql(group_cols: str, min_sample_param: str) -> str:
    """Shared body for the gate-only trimmed-median CTEs below: same bucket,
    same sample-size gating, same n/min_price/max_price as the plain
    hood/citywide CTEs, but ``median`` is WINSORIZED — percentile_cont(0.5)
    restricted to comps within [p10, p90] of their OWN bucket (``b``) — so
    one or two scam-low or luxury-high outliers in a thin bucket can't drag
    the gate's threshold with them. ``b`` computes the [p10, p90] bounds plus
    the FULL-bucket n/min/max (so trimming never touches sample-size gating);
    joining it back to the deduped rows lets the outer FILTER take the median
    over just the trimmed subset. On a bucket right at min_sample, trimming is
    near a no-op (p10/p90 sit close to the extremes) — no special-casing
    needed, same as the plain CTEs."""
    cols = group_cols.split(", ")
    join_on = " AND ".join(f"d.{c} = b.{c}" for c in cols)
    null_check = " AND ".join(f"{c} IS NOT NULL" for c in cols)
    select_cols = ", ".join(f"d.{c}" for c in cols)
    return f"""SELECT {select_cols},
                 percentile_cont(0.5) WITHIN GROUP (ORDER BY d.price)
                   FILTER (WHERE d.price BETWEEN b.p10 AND b.p90) AS median,
                 max(b.n) AS n, max(b.min_price) AS min_price, max(b.max_price) AS max_price
          FROM ({deduped_comps_sql()}) d
          JOIN (
            SELECT {group_cols},
                   percentile_cont(0.10) WITHIN GROUP (ORDER BY price) AS p10,
                   percentile_cont(0.90) WITHIN GROUP (ORDER BY price) AS p90,
                   count(*) AS n, min(price) AS min_price, max(price) AS max_price
            FROM ({deduped_comps_sql()}) bd
            WHERE {null_check}
            GROUP BY {group_cols}
            HAVING count(*) >= %({min_sample_param})s
          ) b ON {join_on}
          GROUP BY {select_cols}"""


def hood_beds_median_cte_trimmed(min_sample_param: str) -> str:
    """Gate-only counterpart to ``hood_beds_median_cte``: same (neighborhood_id,
    beds) bucket and gating, trimmed [p10, p90] median (see
    ``_trimmed_bucket_sql``). Kept as a SEPARATE function rather than a flag on
    ``hood_beds_median_cte`` — that CTE also backs the display layer's
    vs_market read (api/queries.py), which must keep showing the plain median
    as user-facing market rent; only the gate's own threshold gets trimmed."""
    return _trimmed_bucket_sql("neighborhood_id, beds", min_sample_param)


def citywide_beds_median_cte_trimmed(min_sample_param: str) -> str:
    """Gate-only counterpart to ``citywide_beds_median_cte`` — see
    ``hood_beds_median_cte_trimmed`` for why it's a separate function rather
    than a flag on the shared, display-consumed one."""
    return _trimmed_bucket_sql("beds", min_sample_param)
