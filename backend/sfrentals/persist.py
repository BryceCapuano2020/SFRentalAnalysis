"""Database writes for the pipeline: diff, upsert, price history, rejected
ledger, repost chaining, lifecycle, and scrape_runs (DESIGN §4 steps 5-10)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import structlog

from . import comps
from .config import settings
from .models import ParsedListing, Verdict
from .scam import fingerprint, rules
from .scam.context import ScamContext
from .scam.rules import (BELOW_MARKET_REJECT_FACTOR, COMP_MIN_SAMPLE,
                         GATE_PRICE_MAX, GATE_PRICE_MIN, Comp)
from .scraper import repost

log = structlog.get_logger(__name__)

REPOST_LOOKBACK = timedelta(days=90)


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
    gate), and differs from the stored price, ``listings.price`` is updated and a
    ``price_history`` row appended — this is what feeds the price-cut lag. Equal
    or absent prices touch timestamps only (no history spam). An out-of-band
    price is logged and left unapplied (full re-gate is out of scope)."""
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
    # Set-wise: update only the rows whose stored price actually changed, then
    # append a history row for each (RETURNING yields exactly the changed set).
    changed = conn.execute(
        """
        UPDATE listings l SET price = i.price
        FROM unnest(%s::bigint[], %s::int[]) AS i(cl_post_id, price)
        WHERE l.cl_post_id = i.cl_post_id AND l.price IS DISTINCT FROM i.price
        RETURNING l.cl_post_id, l.price
        """,
        ([pid for pid, _ in priced], [pr for _, pr in priced]),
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


# --- REPOST CHAINING (step 7) ---------------------------------------------

def match_repost_group(conn: psycopg.Connection, signature: str | None) -> uuid.UUID | None:
    """Find a matching listing — ACTIVE, or delisted <=90d — whose signature
    shares this one's geohash cell and near-identical simhash; return its
    repost_group_id (minting one if absent). Matching actives groups concurrent
    duplicates (same unit posted many times at once), delisted ones chain
    relists. None when no match."""
    if not signature:
        return None
    geohash = signature.split(":")[0]
    since = datetime.now(timezone.utc) - REPOST_LOOKBACK
    rows = conn.execute(
        "SELECT cl_post_id, signature, repost_group_id FROM listings "
        "WHERE (delisted_at IS NULL OR delisted_at >= %s) "
        "AND signature LIKE %s",
        (since, f"{geohash}:%"),
    ).fetchall()
    for post_id, cand_sig, group_id in rows:
        if repost.matches(signature, cand_sig):
            if group_id is None:
                group_id = uuid.uuid4()
                conn.execute(
                    "UPDATE listings SET repost_group_id = %s WHERE cl_post_id = %s",
                    (group_id, post_id),
                )
            return group_id
    return None


def backfill_repost_groups(conn: psycopg.Connection) -> int:
    """Idempotently group EXISTING active duplicates that predate concurrent-
    listing matching. Within each geohash cell, union active listings whose
    simhashes are within the Hamming threshold and assign every multi-member
    cluster a repost_group_id (reusing any member's existing id). Returns the
    count of listings updated; re-running is a no-op. Grouping needs the Python
    simhash, so this can't be a pure-SQL migration — run once post-deploy."""
    rows = conn.execute(
        "SELECT cl_post_id, signature, repost_group_id FROM listings "
        "WHERE delisted_at IS NULL AND signature IS NOT NULL"
    ).fetchall()
    cells: dict[str, list[tuple[int, str, uuid.UUID | None]]] = {}
    for pid, sig, gid in rows:
        cells.setdefault(sig.split(":")[0], []).append((pid, sig, gid))

    updated = 0
    for members in cells.values():
        if len(members) < 2:
            continue
        # Union-find over the cell by simhash proximity.
        parent = {pid: pid for pid, _, _ in members}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                if repost.matches(members[i][1], members[j][1]):
                    parent[find(members[i][0])] = find(members[j][0])

        clusters: dict[int, list[tuple[int, uuid.UUID | None]]] = {}
        for pid, _, gid in members:
            clusters.setdefault(find(pid), []).append((pid, gid))

        for cluster in clusters.values():
            if len(cluster) < 2:
                continue
            group_id = next((g for _, g in cluster if g is not None), None) \
                or uuid.uuid4()
            stale = [pid for pid, g in cluster if g != group_id]
            if stale:
                conn.execute(
                    "UPDATE listings SET repost_group_id = %s "
                    "WHERE cl_post_id = ANY(%s)",
                    (group_id, stale),
                )
                updated += len(stale)
    return updated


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


# --- DUP FINGERPRINT SIGNALS (read-only; consumed by the later gate) -------

def body_dup_signal(conn: psycopg.Connection, simhash: int | None,
                    exclude_post_id: int) -> dict:
    """Near-dup body signal over ACTIVE listings: how many share ~this body
    (Hamming <= BODY_HAMMING_THRESHOLD), across how many neighborhoods, and the
    asking-price spread among them (ring templates recycled at varied prices).

    4-band blocking (indexed sh_band* equality) narrows to candidates without a
    full-table hamming scan; exact hamming is then applied in Python over that
    small candidate set."""
    empty = {"n_matches": 0, "n_distinct_hoods": 0, "price_spread": 0}
    if simhash is None:
        return empty
    b0, b1, b2, b3 = fingerprint.simhash_bands(simhash)
    rows = conn.execute(
        "SELECT body_simhash, neighborhood_id, price FROM listings "
        "WHERE cl_post_id <> %s AND delisted_at IS NULL AND body_simhash IS NOT NULL "
        "AND (sh_band0 = %s OR sh_band1 = %s OR sh_band2 = %s OR sh_band3 = %s)",
        (exclude_post_id, b0, b1, b2, b3),
    ).fetchall()
    matched, hoods, prices = 0, set(), []
    for sh, hood, price in rows:
        if fingerprint.hamming(sh, simhash) <= fingerprint.BODY_HAMMING_THRESHOLD:
            matched += 1
            if hood is not None:
                hoods.add(hood)
            if price is not None:
                prices.append(price)
    return {"n_matches": matched, "n_distinct_hoods": len(hoods),
            "price_spread": (max(prices) - min(prices)) if prices else 0}


def image_dup_signal(conn: psycopg.Connection, hashes: list[int],
                     exclude_post_id: int) -> dict:
    """Photo-reuse signal over ACTIVE listings: how many share >=1 identical
    dhash, across how many neighborhoods. Exact array overlap (&&) is enough for
    v1 — dhash collisions across genuinely different photos are rare, so per-hash
    hamming isn't warranted yet."""
    if not hashes:
        return {"n_matches": 0, "n_distinct_hoods": 0}
    rows = conn.execute(
        "SELECT neighborhood_id FROM listings "
        "WHERE cl_post_id <> %s AND delisted_at IS NULL AND image_hashes && %s::bigint[]",
        (exclude_post_id, hashes),
    ).fetchall()
    return {"n_matches": len(rows),
            "n_distinct_hoods": len({h for (h,) in rows if h is not None})}


def repost_group_size(conn: psycopg.Connection, signature: str | None) -> int:
    """Read-only count of active/recent listings whose signature repost-matches
    this one (same physical unit relisted or concurrently duplicated). Never
    mints a group id — match_repost_group owns that at write time. Excludes the
    listing itself (a NEW post isn't in ``listings`` yet)."""
    if not signature:
        return 0
    geohash = signature.split(":")[0]
    since = datetime.now(timezone.utc) - REPOST_LOOKBACK
    rows = conn.execute(
        "SELECT signature FROM listings "
        "WHERE (delisted_at IS NULL OR delisted_at >= %s) AND signature LIKE %s",
        (since, f"{geohash}:%"),
    ).fetchall()
    return sum(1 for (sig,) in rows if repost.matches(signature, sig))


# --- SCAM CONTEXT ASSEMBLY (scam gate, step 5) ----------------------------

def build_scam_context(conn: psycopg.Connection, listing: ParsedListing,
                       comp: Comp | None, rule: rules.RuleResult,
                       signature: str | None = None,
                       image_hashes: list[int] | None = None) -> ScamContext:
    """Bundle a listing's stage-2 evidence. The corpus dup/repost queries fire
    ONLY for rule-ambiguous rows — auto-pass/reject rows carry just the cheap
    fields (comp, rule, price/sqft) and never touch the DB here."""
    ppsf = (listing.price / listing.sqft
            if listing.price and listing.sqft else None)
    if rule.decision != "ambiguous":
        return ScamContext(listing, comp, rule, price_per_sqft=ppsf)
    body_simhash = fingerprint.simhash64(listing.body or "")
    return ScamContext(
        listing, comp, rule, price_per_sqft=ppsf,
        repost_group_size=repost_group_size(conn, signature),
        body_dup=body_dup_signal(conn, body_simhash, listing.cl_post_id),
        image_dup=image_dup_signal(conn, image_hashes or [], listing.cl_post_id),
    )


# --- COMPS (scam gate, step 5) --------------------------------------------

def _bucket_median(conn: psycopg.Connection, beds: int, min_sample: int,
                   neighborhood_id: int | None = None) -> int | None:
    """Median active priced rent for a beds bucket (optionally scoped to a
    neighborhood), or None below min_sample. Shared active/priced predicate for
    both comp tiers so the hood and citywide medians stay on the same basis."""
    scope = "" if neighborhood_id is None else "neighborhood_id = %s AND "
    params = [beds] if neighborhood_id is None else [neighborhood_id, beds]
    row = conn.execute(
        f"SELECT {comps.MEDIAN_PRICE_SQL}, count(*) "
        f"FROM listings WHERE {scope}beds = %s AND {comps.ACTIVE_PRICED_SQL}",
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
    return hide_listings(conn, [r[0] for r in rows], "below_market_scam")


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


# --- REFRESH (step 9) ------------------------------------------------------

def refresh_matviews(conn: psycopg.Connection) -> None:
    for mv in ("mv_price_trends", "mv_neighborhood_stats", "mv_delist_norms"):
        try:
            conn.execute(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {mv}")
        except psycopg.errors.ObjectNotInPrerequisiteState:
            # CONCURRENTLY needs a prior populated state; fall back on first run.
            conn.rollback()
            conn.execute(f"REFRESH MATERIALIZED VIEW {mv}")


# --- SCRAPE_RUNS (step 10) -------------------------------------------------

def reconcile_orphaned_runs(conn: psycopg.Connection) -> int:
    """Flip any 'running' row left over from a crashed process to 'interrupted'.
    Safe to call at the start of every cycle: the scheduler runs with
    max_instances=1, so a 'running' row seen here can only be an orphan from a
    process that died before reaching finish_run."""
    cur = conn.execute(
        "UPDATE scrape_runs SET status = 'interrupted', "
        "finished_at = COALESCE(finished_at, now()) WHERE status = 'running'"
    )
    return cur.rowcount


def start_run(conn: psycopg.Connection) -> int:
    return conn.execute(
        "INSERT INTO scrape_runs (started_at, status) VALUES (now(), 'running') "
        "RETURNING id"
    ).fetchone()[0]


def finish_run(conn: psycopg.Connection, run_id: int, status: str,
               *, pages: int = 0, new: int = 0, delisted: int = 0,
               rejected_rule: int = 0, rejected_llm: int = 0,
               parse_errors: int = 0, llm_failopen: int = 0,
               null_rates: dict[str, float] | None = None,
               error: str | None = None) -> None:
    conn.execute(
        "UPDATE scrape_runs SET finished_at = now(), status = %s, pages_fetched = %s, "
        "new_count = %s, delisted_count = %s, rejected_rule = %s, rejected_llm = %s, "
        "parse_errors = %s, llm_failopen = %s, null_rates = %s, error = %s WHERE id = %s",
        (status, pages, new, delisted, rejected_rule, rejected_llm, parse_errors,
         llm_failopen, json.dumps(null_rates) if null_rates else None, error, run_id),
    )


def previous_null_rates(conn: psycopg.Connection, before_run_id: int) -> dict[str, float] | None:
    """Parser-drift baseline (review #26): the most recent completed run's
    per-field NULL rates before ``before_run_id``. None with no prior
    completed run, or one that recorded no rates (pre-migration history, or a
    cycle with no new listings to measure) -- callers fall back to an
    absolute-only drift check in that case."""
    row = conn.execute(
        "SELECT null_rates FROM scrape_runs "
        "WHERE id < %s AND finished_at IS NOT NULL "
        "ORDER BY id DESC LIMIT 1",
        (before_run_id,),
    ).fetchone()
    return row[0] if row and row[0] else None
