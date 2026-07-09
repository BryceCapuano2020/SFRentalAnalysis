"""Comp medians and the below-market re-gate sweep (scam gate, DESIGN §5 gap
fix)."""
from __future__ import annotations

import psycopg

from .. import comps
from ..scam.rules import (ABOVE_PRICE_CAP_REASON,
                          BELOW_MARKET_CITYWIDE_REJECT_FACTOR,
                          BELOW_MARKET_CITYWIDE_SCAM_REASON,
                          BELOW_MARKET_REJECT_FACTOR, BELOW_MARKET_SCAM_REASON,
                          BELOW_PRICE_FLOOR_REASON, COMP_CITYWIDE_MIN_SAMPLE,
                          COMP_MIN_SAMPLE, Comp, GATE_PRICE_FLOOR_PER_BED,
                          LUXURY_CAP_MAX, LUXURY_CAP_PER_BED,
                          NARRATIVE_SCAM_REASON, attrs_text,
                          narrative_scam_signal)
from .lifecycle import hide_listings


def _bucket_median(conn: psycopg.Connection, beds: int, min_sample: int,
                   neighborhood_id: int | None = None) -> int | None:
    """WINSORIZED median active priced rent for a beds bucket (optionally
    scoped to a neighborhood), or None below min_sample. Built over
    ``comps.deduped_comps_sql`` (repost groups collapsed first) so min_sample
    counts distinct physical units, not raw rows — shared active/priced/dedup
    basis for both comp tiers so the hood and citywide medians agree. Median
    is taken over comps within [p10, p90] of the bucket (``bounds``) rather
    than the plain median: a scam-gate median must resist a thin bucket being
    poisoned low by scam outliers or dragged high by luxury ones, same
    rationale as ``comps.hood_beds_median_cte_trimmed``. min_sample gating
    (``bounds.n``) stays the FULL bucket count, unaffected by trimming."""
    scope = "" if neighborhood_id is None else "neighborhood_id = %(nid)s AND "
    params = {"beds": beds} if neighborhood_id is None else {"nid": neighborhood_id, "beds": beds}
    dedup = comps.deduped_comps_sql(f"{scope}beds = %(beds)s")
    row = conn.execute(
        f"""
        WITH bucket AS ({dedup}),
        bounds AS (
          SELECT percentile_cont(0.10) WITHIN GROUP (ORDER BY price) AS p10,
                 percentile_cont(0.90) WITHIN GROUP (ORDER BY price) AS p90,
                 count(*) AS n
          FROM bucket
        )
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY bucket.price)
                 FILTER (WHERE bucket.price BETWEEN bounds.p10 AND bounds.p90),
               max(bounds.n)
        FROM bucket, bounds
        """,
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
    Median is computed per-bucket over all active priced comps, self included,
    WINSORIZED to [p10, p90] of the bucket (``comps.hood_beds_median_cte_trimmed``)
    so a thin bucket a scam listing just landed in can't drag its own gate
    threshold down with it — the reject factor still applies on top (matches
    ``comp_median``, and ``sweep._band_candidates`` uses the same trimmed CTE
    for its below-market band so the two stay consistent)."""
    rows = conn.execute(
        f"""
        WITH comps AS ({comps.hood_beds_median_cte_trimmed('comp_min')})
        SELECT l.cl_post_id
        FROM listings l JOIN comps c
          ON l.neighborhood_id = c.neighborhood_id AND l.beds = c.beds
        WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL AND l.price IS NOT NULL
          AND l.price <= %(reject_factor)s * c.median
        """,
        {"comp_min": COMP_MIN_SAMPLE, "reject_factor": BELOW_MARKET_REJECT_FACTOR},
    ).fetchall()
    return hide_listings(conn, [r[0] for r in rows], BELOW_MARKET_SCAM_REASON)


def regate_below_market_citywide(conn: psycopg.Connection) -> list[int]:
    """Sweep ACTIVE, visible listings against the CITYWIDE per-bed median
    (soft-floor band above the $1k/bed hard floor, DESIGN §5 gap fix) and
    soft-hide any priced deep enough below it to be scam bait rather than a
    genuinely cheap unit. Mirrors ``regate_below_market``'s hood-tier twin,
    but against the wider citywide fallback bucket
    (``comps.citywide_beds_median_cte_trimmed``) and the wider citywide reject
    factor -- a listing this far under the CITY median is scam bait
    regardless of whether its own hood bucket happens to be thin or mature,
    so this pass is NOT scoped to thin-hood listings; it runs unconditionally
    and relies on the ``hidden_at IS NULL`` guard (and pass ordering ahead of
    this one) to avoid double-hiding a row the hood-tier pass already caught."""
    rows = conn.execute(
        f"""
        WITH comps AS ({comps.citywide_beds_median_cte_trimmed('city_min')})
        SELECT l.cl_post_id
        FROM listings l JOIN comps c ON l.beds = c.beds
        WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL AND l.price IS NOT NULL
          AND l.price < %(reject_factor)s * c.median
        """,
        {"city_min": COMP_CITYWIDE_MIN_SAMPLE,
         "reject_factor": BELOW_MARKET_CITYWIDE_REJECT_FACTOR},
    ).fetchall()
    return hide_listings(conn, [r[0] for r in rows], BELOW_MARKET_CITYWIDE_SCAM_REASON)


def regate_over_cap(conn: psycopg.Connection) -> list[int]:
    """Sweep ACTIVE, visible listings against the per-bedroom luxury price cap
    (scam.rules.luxury_price_cap) and soft-hide any now over it. The cap was
    added after ultra-luxury listings had already been accepted and were
    skewing the analytics visuals; this is the one-time-per-listing retro
    catch-up, mirroring regate_below_market's shape. Also keeps catching
    future in-place price edits that clear touch_seen's own cap guard (both
    consult the same ``luxury_price_cap`` single source of truth) but a
    changed ``beds`` value slips past.

    Expression is GREATEST(COALESCE(beds, 1), 1) * LUXURY_CAP_PER_BED, capped
    at LUXURY_CAP_MAX -- parameterized from scam.rules' constants rather than
    hardcoded, so the SQL and Python formulas can never drift apart."""
    rows = conn.execute(
        """
        SELECT cl_post_id FROM listings
        WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL
          AND price > LEAST(%(cap_max)s,
                            GREATEST(COALESCE(beds, 1), 1) * %(cap_per_bed)s)
        """,
        {"cap_max": LUXURY_CAP_MAX, "cap_per_bed": LUXURY_CAP_PER_BED},
    ).fetchall()
    return hide_listings(conn, [r[0] for r in rows], ABOVE_PRICE_CAP_REASON)


def regate_below_floor(conn: psycopg.Connection) -> list[int]:
    """Sweep ACTIVE, visible listings against the per-bedroom hard price floor
    (scam.rules.price_floor) and soft-hide any now under it. Mirrors
    regate_over_cap: the floor was added after under-floor scams had already
    been accepted (a thin/poisoned comp bucket disarmed the below-market rule at
    their ingest), so this is the one-time-per-listing retro catch-up, plus a
    guard for future in-place price edits that drop a listing under its floor
    (touch_seen leaves those unapplied). Expression
    GREATEST(COALESCE(beds, 1), 1) * GATE_PRICE_FLOOR_PER_BED is parameterized
    from the same rules constant so the SQL and Python formulas can't drift."""
    rows = conn.execute(
        """
        SELECT cl_post_id FROM listings
        WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL
          AND price < GREATEST(COALESCE(beds, 1), 1) * %(floor_per_bed)s
        """,
        {"floor_per_bed": GATE_PRICE_FLOOR_PER_BED},
    ).fetchall()
    return hide_listings(conn, [r[0] for r in rows], BELOW_PRICE_FLOOR_REASON)


def regate_narrative(conn: psycopg.Connection) -> list[int]:
    """Sweep ACTIVE, visible listings for classic scam narratives
    (scam.rules.narrative_scam_signal) the ingest gate already screens for --
    comp- and price-independent, so this catches a scam priced AT market that
    every other regate pass structurally cannot. Retro catch-up for listings
    that landed before this rule shipped, or were in-place-edited since.

    Only the REJECT tier is auto-hidden here. The softer LLM-review tier
    (scam_narrative_review) isn't a price-drift signal like the below-market/
    cap/floor passes -- there's nothing that "matures" about it over time, so
    it's caught at ingest like any other ambiguous rule and left alone here
    rather than auto-hidden.

    Runs in Python (not SQL) over the same title+body+attrs text the ingest
    gate scans -- ``rules.attrs_text`` assembles the identical wide-text
    surface ``evaluate()`` uses, so the two can't drift apart."""
    rows = conn.execute(
        "SELECT cl_post_id, title, body, attrs FROM listings "
        "WHERE delisted_at IS NULL AND hidden_at IS NULL"
    ).fetchall()
    hit_ids = []
    for pid, title, body, attrs in rows:
        text = f"{title or ''}\n{body or ''}\n{attrs_text(attrs or {})}"
        signal = narrative_scam_signal(text)
        if signal is not None and signal[0] == "reject":
            hit_ids.append(pid)
    return hide_listings(conn, hit_ids, NARRATIVE_SCAM_REASON)
