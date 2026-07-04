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


def deduped_comps_sql(extra_where: str = "") -> str:
    """Base comp relation, ONE ROW PER PHYSICAL UNIT: a repost farm posting the
    same unit N times must not manufacture N comps, so rows sharing a
    repost_group_id collapse to a single representative priced at their
    group's OWN median (a farm's own dupes can't drag their group's price
    below what a single post of theirs would have shown). A NULL
    repost_group_id (no detected repost) counts on its own, keyed by
    cl_post_id. neighborhood_id/beds ride along in the GROUP BY — constant
    across a group since reposts are the same physical unit — so callers can
    still bucket by them. ``extra_where`` narrows the underlying listings scan
    (e.g. a specific beds/neighborhood) before the collapse."""
    where = ACTIVE_PRICED_SQL if not extra_where else f"{ACTIVE_PRICED_SQL} AND {extra_where}"
    return f"""SELECT COALESCE(repost_group_id::text, cl_post_id::text) AS comp_key,
                 neighborhood_id, beds,
                 {MEDIAN_PRICE_SQL} AS price
          FROM listings
          WHERE {where}
          GROUP BY comp_key, neighborhood_id, beds"""


def hood_beds_median_cte(min_sample_param: str) -> str:
    """CTE body: comp set grouped by (neighborhood_id, beds), with median, n, and
    min/max price (so a caller can flag a zero-spread bucket — all comps at one
    price — without a second scan), thinned to buckets with
    >= %(min_sample_param)s DISTINCT-GROUP comps (built over
    ``deduped_comps_sql`` — see there for why repost groups collapse first).
    Used by the gate's regate pass, the sweep's hood band, and the display
    layer's vs_market/value=good/comps_degenerate — the one grouped-median
    query all three must share."""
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
    ``hood_beds_median_cte`` so the two tiers sit on the same basis."""
    return f"""SELECT beds,
                 {MEDIAN_PRICE_SQL} AS median
          FROM ({deduped_comps_sql()}) deduped
          WHERE beds IS NOT NULL
          GROUP BY beds
          HAVING count(*) >= %({min_sample_param})s"""
