"""THE definition of the comp set: active, priced, not soft-hidden listings,
and the (neighborhood_id, beds)-bucketed median rent over it. The ingest gate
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


def hood_beds_median_cte(min_sample_param: str) -> str:
    """CTE body: comp set grouped by (neighborhood_id, beds), with median, n, and
    min/max price (so a caller can flag a zero-spread bucket — all comps at one
    price — without a second scan), thinned to buckets with
    >= %(min_sample_param)s comps. Used by the gate's regate pass, the sweep's
    hood band, and the display layer's vs_market/value=good/comps_degenerate —
    the one grouped-median query all three must share."""
    return f"""SELECT neighborhood_id, beds,
                 {MEDIAN_PRICE_SQL} AS median,
                 count(*) AS n,
                 min(price) AS min_price, max(price) AS max_price
          FROM listings
          WHERE {ACTIVE_PRICED_SQL}
            AND neighborhood_id IS NOT NULL AND beds IS NOT NULL
          GROUP BY neighborhood_id, beds
          HAVING count(*) >= %({min_sample_param})s"""


def citywide_beds_median_cte(min_sample_param: str) -> str:
    """CTE body: the thin-hood fallback tier — comp set grouped by beds only
    (no neighborhood_id), same predicate and median expression as
    ``hood_beds_median_cte`` so the two tiers sit on the same basis."""
    return f"""SELECT beds,
                 {MEDIAN_PRICE_SQL} AS median
          FROM listings
          WHERE {ACTIVE_PRICED_SQL}
            AND beds IS NOT NULL
          GROUP BY beds
          HAVING count(*) >= %({min_sample_param})s"""
