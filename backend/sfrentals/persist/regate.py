"""Comp medians and the below-market re-gate sweep (scam gate, DESIGN §5 gap
fix)."""
from __future__ import annotations

import psycopg

from .. import comps
from ..scam.rules import (BELOW_MARKET_REJECT_FACTOR, BELOW_MARKET_SCAM_REASON,
                          COMP_MIN_SAMPLE, Comp)
from .lifecycle import hide_listings


def _bucket_median(conn: psycopg.Connection, beds: int, min_sample: int,
                   neighborhood_id: int | None = None) -> int | None:
    """Median active priced rent for a beds bucket (optionally scoped to a
    neighborhood), or None below min_sample. Built over
    ``comps.deduped_comps_sql`` (repost groups collapsed first) so min_sample
    counts distinct physical units, not raw rows — shared active/priced/dedup
    basis for both comp tiers so the hood and citywide medians agree."""
    scope = "" if neighborhood_id is None else "neighborhood_id = %s AND "
    params = [beds] if neighborhood_id is None else [neighborhood_id, beds]
    row = conn.execute(
        f"SELECT {comps.MEDIAN_PRICE_SQL}, count(*) "
        f"FROM ({comps.deduped_comps_sql(f'{scope}beds = %s')}) deduped",
        params,
    ).fetchone()
    if not row or row[0] is None or row[1] < min_sample:
        return None
    return round(row[0])


def comp_median(conn: psycopg.Connection, neighborhood_id: int | None,
                beds: int | None, hood_min: int, citywide_min: int) -> Comp | None:
    """Bed-adjusted active comp median with provenance for the stage-1
    below-market rule. Prefer the neighborhood x beds bucket (>= hood_min active
    comps); when that bucket is too thin to trust, fall back to the CITYWIDE beds
    bucket (>= citywide_min, a higher floor). Bed-adjusted so a studio isn't
    judged against larger units. Returns None only when even the citywide bucket
    is too thin, or beds is unknown. The provenance flag threads through to the
    rules (fallback comps never auto-reject) and the LLM prompt."""
    if beds is None:
        return None
    if neighborhood_id is not None:
        m = _bucket_median(conn, beds, hood_min, neighborhood_id)
        if m is not None:
            return Comp(m, is_citywide=False)
    m = _bucket_median(conn, beds, citywide_min)
    return Comp(m, is_citywide=True) if m is not None else None


def regate_below_market(conn: psycopg.Connection) -> list[int]:
    """Sweep ACTIVE, visible listings against current comps and soft-hide any now
    provably below-market (DESIGN §5 gap fix). The below-market rule runs once at
    ingest against whatever comps existed then; a listing that lands while its
    neighborhood x beds bucket is one comp short of COMP_MIN_SAMPLE slips
    through, and its own arrival is what tips the bucket over — so it is never
    re-judged once trustworthy comps exist. Run each cycle to catch those.

    Hidden (not delisted) so retro scams never masquerade as organic delistings.
    Median is computed per-bucket over all active priced comps, self included:
    with >= COMP_MIN_SAMPLE comps a single scam-priced outlier barely moves the
    median, so it is still caught by the reject factor (matches ``comp_median``
    / the ``comps`` CTE in api/queries.py — all three share the ``comps`` module's
    active/priced predicate and median expression, or its grouped CTE)."""
    rows = conn.execute(
        f"""
        WITH comps AS ({comps.hood_beds_median_cte('comp_min')})
        SELECT l.cl_post_id
        FROM listings l JOIN comps c
          ON l.neighborhood_id = c.neighborhood_id AND l.beds = c.beds
        WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL AND l.price IS NOT NULL
          AND l.price <= %(reject_factor)s * c.median
        """,
        {"comp_min": COMP_MIN_SAMPLE, "reject_factor": BELOW_MARKET_REJECT_FACTOR},
    ).fetchall()
    return hide_listings(conn, [r[0] for r in rows], BELOW_MARKET_SCAM_REASON)
