"""Listing lifecycle: diff intake, upsert, rejected ledger, delist/sweep,
hide/unhide (DESIGN §4 steps 2, 5, 7, 8)."""
from __future__ import annotations

import json
import uuid

import psycopg
import structlog

from ..config import settings
from ..models import ParsedListing, Verdict
from ..scam.rules import (ABOVE_PRICE_CAP_REASON, BELOW_PRICE_FLOOR_REASON,
                          GATE_PRICE_MAX, GATE_PRICE_MIN, luxury_price_cap,
                          price_floor)

log = structlog.get_logger(__name__)

# Marks a rule-stage hard reject soft-hidden via quarantine_listings (DESIGN
# §6). below_market_scam is the deliberate exception: routed through
# hide_listings unprefixed instead (see quarantine_listings, exoneration_
# candidates below), so it stays exoneration-eligible and counted in
# gate_accuracy's M2 -- a single source of truth so that exception can't
# silently drift (it already broke once; migration 0022 back-fixed it).
QUARANTINE_PREFIX = "quarantine:"


# --- DIFF (step 2) ---------------------------------------------------------

def known_ids(conn: psycopg.Connection) -> tuple[set[int], set[int]]:
    """Return (listing ids, rejected ids). New = index ids minus their union."""
    listings = {r[0] for r in conn.execute("SELECT cl_post_id FROM listings")}
    rejected = {r[0] for r in conn.execute("SELECT cl_post_id FROM rejected_listings")}
    return listings, rejected


def touch_seen(conn: psycopg.Connection, items: list[tuple[int, int | None]]) -> None:
    """Mark already-known listings present this cycle, and record in-place price
    edits from the index without a detail re-fetch.

    ``items`` is (cl_post_id, index_price) pairs. All are timestamp-touched.
    Where the index price is present, plausible (within the implausible-price
    gate and the per-bedroom luxury cap/floor), and differs from the stored
    price, ``listings.price`` is updated and a ``price_history`` row appended —
    this is what feeds the price-cut lag. Equal or absent prices touch
    timestamps only (no history spam). An out-of-band, over-cap, or under-floor
    price is logged and left unapplied (full re-gate is out of scope;
    regate.regate_over_cap still catches an already-accepted listing whose beds
    later change under it; a symmetric regate_below_floor is a follow-up)."""
    if not items:
        return
    conn.execute(
        "UPDATE listings SET last_seen = now(), miss_count = 0, delisted_at = NULL "
        "WHERE cl_post_id = ANY(%s)",
        ([pid for pid, _ in items],),
    )
    priced, out_of_band = [], []
    for pid, price in items:
        if price is None:
            continue
        (priced if GATE_PRICE_MIN <= price <= GATE_PRICE_MAX
         else out_of_band).append((pid, price))
    if out_of_band:
        log.warning("index_price_out_of_band", posts=out_of_band,
                    band=(GATE_PRICE_MIN, GATE_PRICE_MAX))
    if not priced:
        return
    # Cap/floor checks need each listing's stored beds (the index page has no
    # beds field) -- one lookup, then filter with the same luxury_price_cap/
    # price_floor helpers the ingest gate and regate_over_cap use, so the
    # thresholds can never drift between call sites.
    beds_by_id = dict(conn.execute(
        "SELECT cl_post_id, beds FROM listings WHERE cl_post_id = ANY(%s)",
        ([pid for pid, _ in priced],),
    ).fetchall())
    capped, over_cap, under_floor = [], [], []
    for pid, price in priced:
        beds = beds_by_id.get(pid)
        if price > luxury_price_cap(beds):
            over_cap.append((pid, price))
        elif price < price_floor(beds):
            under_floor.append((pid, price))
        else:
            capped.append((pid, price))
    if over_cap:
        log.warning("index_price_above_cap", posts=over_cap,
                    reason=ABOVE_PRICE_CAP_REASON)
    if under_floor:
        log.warning("index_price_below_floor", posts=under_floor,
                    reason=BELOW_PRICE_FLOOR_REASON)
    if not capped:
        return
    # Set-wise: update only the rows whose stored price actually changed, then
    # append a history row for each (RETURNING yields exactly the changed set).
    changed = conn.execute(
        """
        UPDATE listings l SET price = i.price
        FROM unnest(%s::bigint[], %s::int[]) AS i(cl_post_id, price)
        WHERE l.cl_post_id = i.cl_post_id AND l.price IS DISTINCT FROM i.price
        RETURNING l.cl_post_id, l.price
        """,
        ([pid for pid, _ in capped], [pr for _, pr in capped]),
    ).fetchall()
    if changed:
        conn.execute(
            "INSERT INTO price_history (cl_post_id, price) "
            "SELECT * FROM unnest(%s::bigint[], %s::int[])",
            ([pid for pid, _ in changed], [pr for _, pr in changed]),
        )


# --- REJECTED LEDGER (step 5) ---------------------------------------------

def record_rejected(conn: psycopg.Connection, post_id: int, verdict: Verdict) -> None:
    """Write a content-free ledger row (idempotent)."""
    conn.execute(
        "INSERT INTO rejected_listings (cl_post_id, stage, reason_code) "
        "VALUES (%s, %s, %s) ON CONFLICT (cl_post_id) DO NOTHING",
        (post_id, verdict.stage, verdict.reason_code),
    )


# --- PERSIST (step 7) ------------------------------------------------------

def upsert_listing(conn: psycopg.Connection, listing: ParsedListing,
                   neighborhood_id: int | None, signature: str | None,
                   repost_group_id: uuid.UUID | None,
                   body_simhash: int | None = None,
                   image_hashes: list[int] | None = None) -> None:
    """Insert/update a clean listing; append price_history on price change.

    ``body_simhash``/``image_hashes`` are stored content fingerprints (signed
    bigints); captured for NEW listings and left as their defaults otherwise."""
    prior = conn.execute(
        "SELECT price FROM listings WHERE cl_post_id = %s", (listing.cl_post_id,)
    ).fetchone()
    conn.execute(
        """
        INSERT INTO listings (
            cl_post_id, subarea, title, body, price, beds, baths, sqft,
            hood_raw, neighborhood_id, lat, lng, image_count, attrs, url,
            posted_at, signature, repost_group_id, concessions, body_simhash,
            image_hashes, last_seen, miss_count
        ) VALUES (
            %(cl_post_id)s, %(subarea)s, %(title)s, %(body)s, %(price)s, %(beds)s,
            %(baths)s, %(sqft)s, %(hood_raw)s, %(neighborhood_id)s, %(lat)s, %(lng)s,
            %(image_count)s, %(attrs)s, %(url)s, %(posted_at)s, %(signature)s,
            %(repost_group_id)s, %(concessions)s, %(body_simhash)s,
            %(image_hashes)s, now(), 0
        )
        ON CONFLICT (cl_post_id) DO UPDATE SET
            title = EXCLUDED.title, body = EXCLUDED.body, price = EXCLUDED.price,
            beds = EXCLUDED.beds, baths = EXCLUDED.baths, sqft = EXCLUDED.sqft,
            hood_raw = EXCLUDED.hood_raw, neighborhood_id = EXCLUDED.neighborhood_id,
            lat = EXCLUDED.lat, lng = EXCLUDED.lng, image_count = EXCLUDED.image_count,
            attrs = EXCLUDED.attrs, signature = EXCLUDED.signature,
            concessions = EXCLUDED.concessions, body_simhash = EXCLUDED.body_simhash,
            image_hashes = EXCLUDED.image_hashes,
            repost_group_id = COALESCE(listings.repost_group_id, EXCLUDED.repost_group_id),
            last_seen = now(), miss_count = 0, delisted_at = NULL
        """,
        {
            "cl_post_id": listing.cl_post_id, "subarea": listing.subarea,
            "title": listing.title, "body": listing.body, "price": listing.price,
            "beds": listing.beds, "baths": listing.baths, "sqft": listing.sqft,
            "hood_raw": listing.hood_raw, "neighborhood_id": neighborhood_id,
            "lat": listing.lat, "lng": listing.lng, "image_count": listing.image_count,
            "attrs": json.dumps(listing.attrs), "url": listing.url,
            "posted_at": listing.posted_at, "signature": signature,
            "repost_group_id": repost_group_id, "concessions": listing.concessions,
            "body_simhash": body_simhash, "image_hashes": image_hashes or [],
        },
    )
    prior_price = prior[0] if prior else None
    if listing.price is not None and listing.price != prior_price:
        conn.execute(
            "INSERT INTO price_history (cl_post_id, price) VALUES (%s, %s)",
            (listing.cl_post_id, listing.price),
        )


def hide_listings(conn: psycopg.Connection, post_ids: list[int],
                  reason: str) -> list[int]:
    """Reversibly soft-hide scam-suspect listings: stamp hidden_at/hidden_reason
    (orthogonal to delisted_at — liveness is untouched) so they vanish from every
    read surface, and record a content-free 'retro' ledger row so they still feed
    the scam-rate stat. Idempotent; already-hidden ids are skipped. Returns the
    ids newly hidden."""
    if not post_ids:
        return []
    rows = conn.execute(
        "UPDATE listings SET hidden_at = now(), hidden_reason = %s "
        "WHERE cl_post_id = ANY(%s) AND hidden_at IS NULL "
        "RETURNING cl_post_id",
        (reason, post_ids),
    ).fetchall()
    hidden = [r[0] for r in rows]
    if hidden:
        conn.execute(
            "INSERT INTO rejected_listings (cl_post_id, stage, reason_code) "
            "SELECT id, 'retro', %s FROM unnest(%s::bigint[]) AS id "
            "ON CONFLICT (cl_post_id) DO NOTHING",
            (reason, hidden),
        )
    return hidden


def quarantine_listings(conn: psycopg.Connection, reasons: dict[int, str]) -> list[int]:
    """Soft-hide rule-stage hard rejects immediately after ``upsert_listing``
    persists them (DESIGN §6 bounded reversal): stamps ``hidden_reason =
    'quarantine:<reason_code>'`` so the row is excluded from every read surface,
    comp, and sweep pass exactly like any other hide, but is never served.
    Unlike ``hide_listings``, writes no ledger row -- the caller already wrote
    the ``stage='rule'`` row via ``record_rejected`` before calling this, and a
    second (conflicting, no-op) 'retro' row would misrepresent the reject
    stage. Purged after ``settings.quarantine_ttl_days`` by
    ``maintenance.purge_expired_quarantine``. Idempotent; returns ids newly
    quarantined.

    ``below_market_scam`` and ``below_market_citywide_scam`` never reach here
    -- pipeline.py routes each through ``hide_listings`` instead (unprefixed,
    same reason as their sweep-time twins ``regate.regate_below_market`` /
    ``regate.regate_below_market_citywide``), so they stay exoneration-
    eligible and counted in gate_accuracy's M2 rather than falling into this
    reject-and-forget path."""
    if not reasons:
        return []
    rows = conn.execute(
        "UPDATE listings SET hidden_at = now(), "
        f"hidden_reason = '{QUARANTINE_PREFIX}' || r.reason "
        "FROM unnest(%s::bigint[], %s::text[]) AS r(cl_post_id, reason) "
        "WHERE listings.cl_post_id = r.cl_post_id AND listings.hidden_at IS NULL "
        "RETURNING listings.cl_post_id",
        (list(reasons), list(reasons.values())),
    ).fetchall()
    return [r[0] for r in rows]


def unhide_listings(conn: psycopg.Connection, post_ids: list[int]) -> int:
    """Inverse of hide_listings: clear hidden_at/hidden_reason so rows resurface.
    The 'retro' ledger row is left in place — the scam-rate stat is a historical
    record of what was flagged, not current visibility. Returns rows unhidden."""
    if not post_ids:
        return 0
    return conn.execute(
        "UPDATE listings SET hidden_at = NULL, hidden_reason = NULL "
        "WHERE cl_post_id = ANY(%s) AND hidden_at IS NOT NULL",
        (post_ids,),
    ).rowcount


# --- LIFECYCLE (step 8) ----------------------------------------------------

def delist(conn: psycopg.Connection, reasons: dict[int, str]) -> int:
    """Immediately delist ids whose detail page just returned a removal verdict,
    recording Craigslist's reason (``{cl_post_id: delist_reason}``)."""
    if not reasons:
        return 0
    cur = conn.execute(
        "UPDATE listings l SET delisted_at = now(), delist_reason = r.reason "
        "FROM unnest(%s::bigint[], %s::text[]) AS r(cl_post_id, reason) "
        "WHERE l.cl_post_id = r.cl_post_id AND l.delisted_at IS NULL",
        (list(reasons), list(reasons.values())),
    )
    return cur.rowcount


def sweep_absent(conn: psycopg.Connection, present_ids: list[int],
                 miss_limit: int = settings.miss_limit) -> int:
    """Increment miss_count for active listings absent this cycle, delisting
    those that reach miss_limit. Returns the number newly delisted. The removal
    reason is unknown at sweep time (the URL isn't re-fetched here) — a follow-up
    recheck backfills delist_reason via ``delists_needing_reason``."""
    conn.execute(
        "UPDATE listings SET miss_count = miss_count + 1 "
        "WHERE delisted_at IS NULL AND NOT (cl_post_id = ANY(%s))",
        (present_ids,),
    )
    cur = conn.execute(
        "UPDATE listings SET delisted_at = now() "
        "WHERE delisted_at IS NULL AND miss_count >= %s",
        (miss_limit,),
    )
    return cur.rowcount


def delists_needing_reason(conn: psycopg.Connection, limit: int) -> list[tuple[int, str]]:
    """Recently sweep-delisted listings still missing a removal reason, newest
    first, up to ``limit`` (the per-cycle recheck cap). Bounded to the trailing
    7 days so this stays a small, self-healing backlog: delists deferred past the
    cap (or whose recheck fetch failed) are retried here next cycle, and anything
    older than the window is abandoned rather than re-fetched forever."""
    rows = conn.execute(
        "SELECT cl_post_id, url FROM listings "
        "WHERE delisted_at IS NOT NULL AND delist_reason IS NULL "
        "AND delisted_at >= now() - interval '7 days' "
        "ORDER BY delisted_at DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def set_delist_reason(conn: psycopg.Connection, reasons: dict[int, str]) -> None:
    """Backfill delist_reason on already-delisted ids (sweep recheck). Only touches
    rows still missing a reason, so a stale recheck can't clobber a fresh verdict."""
    if not reasons:
        return
    conn.execute(
        "UPDATE listings l SET delist_reason = r.reason "
        "FROM unnest(%s::bigint[], %s::text[]) AS r(cl_post_id, reason) "
        "WHERE l.cl_post_id = r.cl_post_id AND l.delist_reason IS NULL",
        (list(reasons), list(reasons.values())),
    )


# --- GATE-ACCURACY RECHECK (§6 persistence tradeoff) ------------------------

# A hidden row keeps recheck-eligible while never checked or last seen 'live';
# stops once a terminal outcome lands, or once it's aged past the max window
# (a wrongful hide that stays unproven this long isn't worth chasing forever).
HIDDEN_RECHECK_TTL_DAYS = 7
HIDDEN_RECHECK_MAX_AGE_DAYS = 45


def hidden_needing_recheck(conn: psycopg.Connection, limit: int) -> list[tuple[int, str]]:
    """Hidden, still-live listings due a gate-accuracy CL-page recheck: never
    rechecked or past the TTL, no terminal outcome recorded yet ('live' keeps
    recurring; flagged/expired/deleted/gone_404 don't), and hidden within the
    max-age window. Oldest-hidden first, up to ``limit`` (the per-cycle cap)."""
    rows = conn.execute(
        f"""
        SELECT cl_post_id, url FROM listings
        WHERE hidden_at IS NOT NULL AND delisted_at IS NULL
          AND (hidden_recheck_outcome IS NULL OR hidden_recheck_outcome = 'live')
          AND (hidden_rechecked_at IS NULL
               OR hidden_rechecked_at < now() - interval '{HIDDEN_RECHECK_TTL_DAYS} days')
          AND hidden_at >= now() - interval '{HIDDEN_RECHECK_MAX_AGE_DAYS} days'
        ORDER BY hidden_at ASC LIMIT %s
        """,
        (limit,),
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def record_hidden_recheck(conn: psycopg.Connection, outcomes: dict[int, str]) -> None:
    """Persist gate-accuracy recheck outcomes. Only stamps hidden_rechecked_at/
    hidden_recheck_outcome — never delisted_at (the row is still live) and never
    hidden_at/hidden_reason (unhiding a proven-wrongful hide is a later, separate
    concern)."""
    if not outcomes:
        return
    conn.execute(
        "UPDATE listings l SET hidden_rechecked_at = now(), "
        "hidden_recheck_outcome = r.outcome "
        "FROM unnest(%s::bigint[], %s::text[]) AS r(cl_post_id, outcome) "
        "WHERE l.cl_post_id = r.cl_post_id",
        (list(outcomes), list(outcomes.values())),
    )


# --- AUTO-EXONERATION (§6: self-heal for wrongly hidden listings) ----------

# Ground truth, never overturned: CL's own confirmation, or a content tie to
# one (ring condemnation shares a CL-flagged seed's evidence). A recheck outcome
# of 'flagged' is the same ground truth arriving late, and blocks exoneration
# regardless of hidden_reason -- checked separately below, not folded into this
# tuple, since it applies to every reason class including below_market_scam.
NEVER_EXONERATE_REASONS = ("cl_flagged", "scam_ring_cl", "scam_ring_group")


def exoneration_candidates(conn: psycopg.Connection) -> list[tuple]:
    """Hidden, live, not-yet-exonerated rows eligible for sweep.exonerate_hidden
    to judge. Excludes NEVER_EXONERATE_REASONS, any row ever recheck-confirmed
    'flagged' (ground truth, regardless of reason), rows already exonerated
    once (``exonerated_at`` is a permanent flap guard: a later re-hide never
    clears it, so that row can never re-enter this query), and quarantine rows
    (``hidden_reason LIKE 'quarantine:%'`` -- DESIGN §6 ingest-reject audit
    copies, not a sweep hide to appeal; they self-resolve via TTL purge, not
    exoneration). ``below_market_scam`` and ``below_market_citywide_scam`` are
    deliberately NOT quarantine-prefixed (see ``quarantine_listings``), so
    neither is ever excluded by this filter -- ingest-time and sweep-time
    below-market hides (hood or citywide tier) are equally eligible here.
    Oldest-hidden first; the reason-specific criteria and the
    per-cycle cap are the caller's job. Returns (cl_post_id, hidden_reason,
    hidden_at, hidden_recheck_outcome, hidden_rechecked_at, neighborhood_id,
    beds, price)."""
    return conn.execute(
        f"""
        SELECT cl_post_id, hidden_reason, hidden_at, hidden_recheck_outcome,
               hidden_rechecked_at, neighborhood_id, beds, price
        FROM listings
        WHERE hidden_at IS NOT NULL AND delisted_at IS NULL
          AND exonerated_at IS NULL
          AND NOT (hidden_reason = ANY(%s))
          AND hidden_reason NOT LIKE '{QUARANTINE_PREFIX}%%'
          AND (hidden_recheck_outcome IS NULL OR hidden_recheck_outcome <> 'flagged')
        ORDER BY hidden_at ASC
        """,
        (list(NEVER_EXONERATE_REASONS),),
    ).fetchall()


def exonerate(conn: psycopg.Connection, post_ids: list[int]) -> int:
    """Reverse proven-wrongful hides: unhide (visibility), stamp the permanent
    exonerated_at flap guard, and reset the recheck fields so a future re-hide
    of the same row starts a fresh recheck cycle instead of inheriting a stale
    outcome. The 'retro' ledger row is deleted here (unlike a plain unhide,
    which keeps it for audit) -- once a hide is reversed the listing is
    genuinely accepted again, and scam_rate's accepted/rejected split assumes a
    listing is never counted as both; leaving the ledger row would double-count
    it (DESIGN §6)."""
    if not post_ids:
        return 0
    n = unhide_listings(conn, post_ids)
    conn.execute(
        "UPDATE listings SET exonerated_at = now(), hidden_recheck_outcome = NULL, "
        "hidden_rechecked_at = NULL WHERE cl_post_id = ANY(%s)",
        (post_ids,),
    )
    conn.execute(
        "DELETE FROM rejected_listings WHERE cl_post_id = ANY(%s) AND stage = 'retro'",
        (post_ids,),
    )
    return n
