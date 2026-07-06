"""Repost chaining and duplicate-fingerprint corpus signals feeding the scam
gate (DESIGN §4 step 7, §5 step 5)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import psycopg

from ..models import ParsedListing
from ..scam import fingerprint, rules
from ..scam.context import ScamContext
from ..scam.rules import Comp
from ..scraper import repost

REPOST_LOOKBACK = timedelta(days=90)


# --- REPOST CHAINING (step 7) ---------------------------------------------

def match_repost_group(conn: psycopg.Connection, signature: str | None,
                       price: int | None = None, beds: int | None = None
                       ) -> uuid.UUID | None:
    """Find a matching listing — ACTIVE, or delisted <=90d — whose signature
    shares this one's geohash cell and near-identical simhash AND whose
    price/beds pass repost.plausible_relist against this listing's own (the
    distinctness backstop -- body/location alone false-merges a property
    manager's shared multi-unit template); return its repost_group_id
    (minting one if absent). Matching actives groups concurrent duplicates
    (same unit posted many times at once), delisted ones chain relists. None
    when no match."""
    if not signature:
        return None
    geohash = signature.split(":")[0]
    since = datetime.now(timezone.utc) - REPOST_LOOKBACK
    rows = conn.execute(
        "SELECT cl_post_id, signature, repost_group_id, price, beds FROM listings "
        "WHERE (delisted_at IS NULL OR delisted_at >= %s) "
        "AND signature LIKE %s",
        (since, f"{geohash}:%"),
    ).fetchall()
    for post_id, cand_sig, group_id, cand_price, cand_beds in rows:
        if (repost.matches(signature, cand_sig)
                and repost.plausible_relist(price, beds, cand_price, cand_beds)):
            if group_id is None:
                group_id = uuid.uuid4()
                conn.execute(
                    "UPDATE listings SET repost_group_id = %s WHERE cl_post_id = %s",
                    (group_id, post_id),
                )
            return group_id
    return None


def repost_group_shape(conn: psycopg.Connection, group_id) -> dict:
    """Shape of an ALREADY-ASSIGNED repost_group's full membership (sweep.py's
    ring guardrail (a)): distinct neighborhoods, price spread, and whether any
    two members' active windows overlap or share a posting date. Needed
    because match_repost_group groups CONCURRENT duplicates (a template farm
    posting one unit as many "different" ones at once) the same way it chains
    SEQUENTIAL relists (one unit reposted over time) -- this distinguishes
    them. A member's active window is [posted_at or first_seen, delisted_at or
    now]. Never mints a group id (match_repost_group owns that)."""
    rows = conn.execute(
        "SELECT neighborhood_id, price, posted_at, first_seen, delisted_at "
        "FROM listings WHERE repost_group_id = %s",
        (group_id,),
    ).fetchall()
    hoods = {h for h, _, _, _, _ in rows if h is not None}
    prices = [p for _, p, _, _, _ in rows if p is not None]
    spans = [(posted or seen, delisted or datetime.now(timezone.utc))
             for _, _, posted, seen, delisted in rows]
    concurrent = any(
        (s1 <= e2 and s2 <= e1) or s1.date() == s2.date()
        for i, (s1, e1) in enumerate(spans)
        for s2, e2 in spans[i + 1:]
    )
    return {"n_distinct_hoods": len(hoods),
            "price_spread": (max(prices) - min(prices)) if prices else 0,
            "concurrent": concurrent}


def backfill_repost_groups(conn: psycopg.Connection) -> int:
    """Idempotently group EXISTING active duplicates that predate concurrent-
    listing matching. Within each geohash cell, union active listings whose
    simhashes are within the Hamming threshold AND whose price/beds pass
    repost.plausible_relist (same distinctness backstop as match_repost_group),
    and assign every multi-member cluster a repost_group_id (reusing any
    member's existing id). Returns the count of listings updated; re-running
    is a no-op. Grouping needs the Python simhash, so this can't be a pure-SQL
    migration — run once post-deploy."""
    rows = conn.execute(
        "SELECT cl_post_id, signature, repost_group_id, price, beds FROM listings "
        "WHERE delisted_at IS NULL AND signature IS NOT NULL"
    ).fetchall()
    cells: dict[str, list[tuple[int, str, uuid.UUID | None, int | None, int | None]]] = {}
    for pid, sig, gid, price, beds in rows:
        cells.setdefault(sig.split(":")[0], []).append((pid, sig, gid, price, beds))

    updated = 0
    for members in cells.values():
        if len(members) < 2:
            continue
        # Union-find over the cell by simhash proximity.
        parent = {pid: pid for pid, _, _, _, _ in members}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                mi, mj = members[i], members[j]
                if (repost.matches(mi[1], mj[1])
                        and repost.plausible_relist(mi[3], mi[4], mj[3], mj[4])):
                    parent[find(mi[0])] = find(mj[0])

        clusters: dict[int, list[tuple[int, uuid.UUID | None]]] = {}
        for pid, _, gid, _, _ in members:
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


def repost_group_signal(conn: psycopg.Connection, signature: str | None) -> dict:
    """Read-only repost/duplicate-group signal: how many active/recent listings
    repost-match this one (same physical unit relisted or concurrently
    duplicated), across how many neighborhoods, and their asking-price spread
    (a legit relist keeps one hood/price; a farm duplicates across both). Never
    mints a group id — match_repost_group owns that at write time. Excludes the
    listing itself (a NEW post isn't in ``listings`` yet)."""
    empty = {"n_matches": 0, "n_distinct_hoods": 0, "price_spread": 0}
    if not signature:
        return empty
    geohash = signature.split(":")[0]
    since = datetime.now(timezone.utc) - REPOST_LOOKBACK
    rows = conn.execute(
        "SELECT signature, neighborhood_id, price FROM listings "
        "WHERE (delisted_at IS NULL OR delisted_at >= %s) AND signature LIKE %s",
        (since, f"{geohash}:%"),
    ).fetchall()
    matched, hoods, prices = 0, set(), []
    for sig, hood, price in rows:
        if repost.matches(signature, sig):
            matched += 1
            if hood is not None:
                hoods.add(hood)
            if price is not None:
                prices.append(price)
    return {"n_matches": matched, "n_distinct_hoods": len(hoods),
            "price_spread": (max(prices) - min(prices)) if prices else 0}


def repost_group_size(conn: psycopg.Connection, signature: str | None) -> int:
    """Scalar view of repost_group_signal's match count — the plain int
    ScamContext/the LLM prompt render."""
    return repost_group_signal(conn, signature)["n_matches"]


# --- SCAM CONTEXT ASSEMBLY (scam gate, step 5) ----------------------------

def build_scam_context(conn: psycopg.Connection, listing: ParsedListing,
                       comp: Comp | None, rule: rules.RuleResult,
                       signature: str | None = None,
                       image_hashes: list[int] | None = None) -> ScamContext:
    """Bundle a listing's stage-2 evidence. The corpus dup/repost queries fire
    for every non-rejected row (indexed, near-free at current volume) — a
    rule-reject never persists and is skipped to keep that path cheap.

    A rule-PASS whose own dup evidence is farm-shaped (rules.is_farm_shaped —
    same body/photos spread across neighborhoods or recycled at a materially
    different price) demotes to ambiguous with reason 'dup_corroborated' so it
    joins the LLM batch instead of rule-passing unread. A legit relist (one
    hood, one price) stays pass.

    A rule-PASS that claims photos (image_count > 0) but captured zero image
    hashes demotes to ambiguous 'image_hash_missing' instead: the image-dup
    signal above is blind for this row (nothing to hash against), so "has
    photos" can't be trusted to have corroborated anything -- checked before
    the farm-shape test since that test's own image_dup component is equally
    blind here. image_count == 0 is a different, already-handled path (no
    photos claimed at all) and never trips this."""
    ppsf = (listing.price / listing.sqft
            if listing.price and listing.sqft else None)
    attrs_excerpt = rules.free_text_excerpt(listing.attrs)
    if rule.decision == "reject":
        return ScamContext(listing, comp, rule, price_per_sqft=ppsf,
                            attrs_excerpt=attrs_excerpt)
    body_simhash = fingerprint.simhash64(listing.body or "")
    body_dup = body_dup_signal(conn, body_simhash, listing.cl_post_id)
    image_dup = image_dup_signal(conn, image_hashes or [], listing.cl_post_id)
    repost_sig = repost_group_signal(conn, signature)
    if rule.decision == "pass":
        if listing.image_count > 0 and not (image_hashes or []):
            rule = rules.RuleResult("ambiguous", "image_hash_missing")
        elif rules.is_farm_shaped(body_dup, image_dup, repost_sig):
            rule = rules.RuleResult("ambiguous", "dup_corroborated")
    return ScamContext(
        listing, comp, rule, price_per_sqft=ppsf,
        repost_group_size=repost_sig["n_matches"],
        body_dup=body_dup, image_dup=image_dup,
        attrs_excerpt=attrs_excerpt,
    )
