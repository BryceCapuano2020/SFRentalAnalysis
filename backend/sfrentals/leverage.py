"""Transparent negotiation-leverage model.

Every composite exposes its raw inputs, sample sizes, and the thresholds
themselves (see ``methodology()``) so the UI can show the work — no opaque
scores. Five components, one point each; a documented rule maps points to a
tier. Pure functions over plain inputs (no DB): the SQL renderings in
api/queries.py read the SAME named constants below, and tests assert the two
agree, so the endpoints and /meta/methodology can never drift from the code.
"""
from __future__ import annotations

from .scam.rules import COMP_MIN_SAMPLE

# Minimum delist-norm sample before a bucket's median days-to-delist is trusted
# for the market_time ratio; below it we fall back to the citywide per-beds row.
NORM_MIN_SAMPLE = 5

# Sub-2-day bucket medians are young-tracker artifacts, not market signal.
MIN_CREDIBLE_NORM_DAYS = 2.0

# --- tier scoring thresholds (one point each; named so methodology can't drift) --
STALE_RATIO = 1.5          # DOM / norm median days-to-delist above this = stale
CUT_DEPTH = 0.05           # net cumulative cut of >= 5%
REPOST_SIZE = 3            # repost group of >= 3 = a churny / hard-to-move unit
PRICE_POSITION_HI = 0.75   # priced in the top quartile of its comp bucket
COMPETITION_HI = 8         # with >= this many active comps (renter alternatives)

STRONG_MIN_POINTS = 3      # >= 3 points -> strong; 1-2 -> moderate; 0 -> limited
MODERATE_MIN_POINTS = 1
# Of the five components, cuts/repost/competition are always informative; the
# two market anchors (price_position, market_time) require data. Below this many
# informative components the tier is null with reason "insufficient_data" — i.e.
# we lack BOTH anchors.
MIN_INFORMATIVE = 4

TIERS = ("strong", "moderate", "limited")


def assess(*, percentile: float | None, comp_n: int | None, dom: int | None,
           hood_median: float | None, hood_n: int | None,
           city_median: float | None, city_n: int | None,
           cut_count: int, total_cut_pct: float | None,
           group_size: int, group_days: int | None) -> dict:
    """Build the five components (each with its raw inputs) and the composite
    tier from plain inputs. ``percentile`` is the listing's price rank in its
    active comp bucket [0,1]; ``total_cut_pct`` is the net (last-initial)/initial
    over price_history; ``comp_n`` is the qualified (>= COMP_MIN_SAMPLE) bucket
    size, None when thin. Returns {tier, reason, components}."""
    comp_n = comp_n or 0
    dom = dom or 0

    # price_position — null below COMP_MIN_SAMPLE (sample honesty).
    pp_ok = comp_n >= COMP_MIN_SAMPLE and percentile is not None
    pp_raw = percentile if pp_ok else None
    price_position = {"percentile": round(percentile, 4) if pp_ok else None,
                      "n": comp_n}

    # market_time — hood bucket preferred, citywide fallback, null when both thin.
    if hood_n and hood_n >= NORM_MIN_SAMPLE:
        norm_median, norm_n, scope = hood_median, hood_n, "neighborhood"
    elif city_n and city_n >= NORM_MIN_SAMPLE:
        norm_median, norm_n, scope = city_median, city_n, "citywide"
    else:
        norm_median = norm_n = scope = None
    if norm_median is not None and norm_median < MIN_CREDIBLE_NORM_DAYS:
        norm_median = norm_n = scope = None
    ratio_raw = dom / norm_median if norm_median else None
    market_time = {
        "ratio": round(ratio_raw, 2) if ratio_raw is not None else None,
        "dom": dom, "norm_median": round(norm_median, 1) if norm_median else None,
        "norm_n": norm_n, "scope": scope,
    }

    # cuts — cumulative_pct is the net drop, clamped to <= 0 (a net raise shows 0).
    cum = total_cut_pct if (total_cut_pct is not None and total_cut_pct < 0) else 0.0
    cuts = {"count": cut_count, "cumulative_pct": round(cum, 4)}

    repost_persistence = {"group_size": group_size, "group_days": group_days}
    competition = {"active_comps": comp_n}

    components = {
        "price_position": price_position, "market_time": market_time,
        "cuts": cuts, "repost_persistence": repost_persistence,
        "competition": competition,
    }

    informative = 3 + (pp_raw is not None) + (ratio_raw is not None)
    if informative < MIN_INFORMATIVE:
        return {"tier": None, "reason": "insufficient_data", "components": components}

    points = (
        (1 if ratio_raw is not None and ratio_raw > STALE_RATIO else 0)
        + (1 if cut_count >= 1 else 0)
        + (1 if total_cut_pct is not None and total_cut_pct <= -CUT_DEPTH else 0)
        + (1 if group_size >= REPOST_SIZE else 0)
        + (1 if pp_raw is not None and pp_raw >= PRICE_POSITION_HI
                and comp_n >= COMPETITION_HI else 0)
    )
    tier = ("strong" if points >= STRONG_MIN_POINTS
            else "moderate" if points >= MODERATE_MIN_POINTS else "limited")
    return {"tier": tier, "reason": None, "components": components}


def methodology() -> dict:
    """Machine-readable methodology sourced from the constants above (single
    source of truth) — the /methodology page renders this verbatim."""
    return {
        "components": [
            {
                "name": "price_position",
                "description": "The listing's price rank (percentile) within its "
                "active neighborhood x beds comp bucket. A high percentile means "
                "it is priced above the field.",
                "inputs": ["comps percentile [0,1]", "comp bucket size n"],
                "thresholds": {"min_sample": COMP_MIN_SAMPLE,
                               "overpriced_percentile": PRICE_POSITION_HI,
                               "competition_min": COMPETITION_HI},
            },
            {
                "name": "market_time",
                "description": "Ratio of the listing's days-on-market to its "
                "bucket's median days-to-delist (trailing 90 days). > 1 means it "
                "is lingering longer than peers usually last.",
                "inputs": ["days_on_market", "median days-to-delist", "sample n",
                           "scope (neighborhood|citywide)"],
                "thresholds": {"norm_min_sample": NORM_MIN_SAMPLE,
                               "stale_ratio": STALE_RATIO,
                               "min_credible_norm_days": MIN_CREDIBLE_NORM_DAYS},
            },
            {
                "name": "cuts",
                "description": "Downward price changes observed over the "
                "listing's price history. count = number of decreases; "
                "cumulative_pct = net (last-initial)/initial, 0 when never cut.",
                "inputs": ["decrease count", "cumulative % change"],
                "thresholds": {"cut_depth": CUT_DEPTH},
            },
            {
                "name": "repost_persistence",
                "description": "Size of the listing's repost group and how long "
                "it has churned (days since the group's first sighting). Larger "
                "groups signal a unit the market keeps rejecting.",
                "inputs": ["group_size", "group_days"],
                "thresholds": {"group_size": REPOST_SIZE},
            },
            {
                "name": "competition",
                "description": "Active comps in the bucket — the renter's "
                "alternatives. More actives = more leverage.",
                "inputs": ["active_comps"],
                "thresholds": {"competition_min": COMPETITION_HI},
            },
        ],
        "tiers": {
            "rule": "One point per satisfied signal. strong when points >= "
            f"{STRONG_MIN_POINTS}; moderate when points >= {MODERATE_MIN_POINTS}; "
            "otherwise limited.",
            "points": [
                f"market_time ratio > {STALE_RATIO}",
                "cuts count >= 1 (any price decrease)",
                f"cuts cumulative_pct <= -{CUT_DEPTH} (net cut >= "
                f"{round(CUT_DEPTH * 100)}%)",
                f"repost_persistence group_size >= {REPOST_SIZE}",
                f"price_position percentile >= {PRICE_POSITION_HI} AND "
                f"competition active_comps >= {COMPETITION_HI}",
            ],
            "strong_min_points": STRONG_MIN_POINTS,
            "moderate_min_points": MODERATE_MIN_POINTS,
            "insufficient_data": {
                "min_informative_components": MIN_INFORMATIVE,
                "reason": "Tier is null when neither market anchor "
                "(price_position or market_time) has enough data; "
                "cuts/repost/competition alone are too weak to grade.",
            },
        },
        "caveats": [
            "Comps and competition are over ACTIVE listings only; a thin bucket "
            f"(< {COMP_MIN_SAMPLE}) yields a null price_position and 0 competition.",
            "market_time norms cover the trailing 90 days and fall back from the "
            "neighborhood bucket to a citywide per-beds row when the local sample "
            f"is thin (< {NORM_MIN_SAMPLE}); norms below {MIN_CREDIBLE_NORM_DAYS} "
            "days are discarded as not yet credible.",
            "Signals describe listing conditions, not a guaranteed discount; use "
            "them to prioritize where to negotiate.",
        ],
    }
