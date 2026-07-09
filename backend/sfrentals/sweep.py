"""Per-cycle second-look sweep (DESIGN §5 gap fix).

The ingest gate judges each listing ONCE, against whatever comps existed that
day. But comps mature, Craigslist's own moderation flags arrive, and dup
clusters grow — evidence the day-one verdict never saw. This sweep re-judges
already-accepted listings against that fresh evidence, in three passes ordered
cheapest-first so the expensive LLM never re-reviews a row a cheaper pass hid:

1. Extreme-tier auto-hide  — persist.regate_below_market (<=25% of a mature hood
   median; deterministic, free), persist.regate_below_market_citywide (<45% of
   a mature CITYWIDE median, the soft-floor band above the per-bed hard floor;
   deterministic, free), persist.regate_over_cap (over the per-bedroom luxury
   price ceiling; deterministic, free), persist.regate_below_floor (under
   the per-bedroom hard price floor; deterministic, free), and
   persist.regate_narrative (classic scam narrative/contact tells, comp- and
   price-independent; deterministic, free — the one pass here that can catch
   a scam priced AT market).
2. Scam-ring condemnation  — near-dup siblings of two seed sources (simhash
   band match; free). Seed source A: CL-flagged (ground-truth) scams. Seed
   source B: fast-delisted AND below-market listings — fast delisting ALONE
   is noisy (most 6-24h delists are legit churn), but fast-delist AND
   below-market is high-precision (307 of 681 fast-delisted 1BRs were also
   below-market) — a scam CL (or our own absence-sweep) removes within hours
   still leaves its fingerprint siblings live on the board, so this seeds
   prevention of siblings, not just retro-cleanup of the already-gone row.
   Condemnations from source B carry a distinct 'scam_ring_fastdelist' reason
   so the corpus stays traceable to which seed type caught it. A candidate
   sharing a seed's repost_group is shape-tested rather than flat-skipped: a
   farm-shaped group (concurrent members, >=2 hoods or a >FARM_PRICE_SPREAD
   ask) is condemned too — repost-group matching links concurrent
   template-farm duplicates the same way it chains true sequential relists.
3. LLM band re-review      — the ambiguous below-market band PLUS active
   listings whose stored fingerprint is farm-shaped-duplicated regardless of
   price, one batched call, rate-limited by a 7-day per-listing TTL and a
   per-cycle cap.
4. Auto-exoneration        — reason-aware self-heal for wrongly hidden
   listings (below-market prices that recompute clean, or LLM/band hides with
   positive innocence evidence). Runs last: it only ever un-hides, so pass
   order with 1-3 doesn't matter for correctness, but it's placed after them so
   a row re-hidden by fresh evidence this same cycle is never also exonerated.

Orchestration lives here (pipeline.py just calls ``run_sweep``); the pure DB
primitives it composes live in persist.py.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg
import structlog

from . import comps, persist
from .config import settings
from .models import ParsedListing
from .scam import fingerprint, gate, rules
from .scam.rules import (BELOW_MARKET_AMBIGUOUS_FACTOR,
                         BELOW_MARKET_CITYWIDE_FACTOR,
                         BELOW_MARKET_CITYWIDE_REJECT_FACTOR,
                         BELOW_MARKET_CITYWIDE_SCAM_REASON,
                         BELOW_MARKET_REJECT_FACTOR, BELOW_MARKET_SCAM_REASON,
                         COMP_CITYWIDE_MIN_SAMPLE, COMP_MIN_SAMPLE,
                         FARM_PRICE_SPREAD)

log = structlog.get_logger(__name__)

# Operational tunables (settings.regate_review_ttl_days / regate_batch_cap /
# cl_flag_lookback_days):
# - review TTL: a clean (or fail-open) LLM verdict holds this long before the
#   listing is eligible for re-review — price/comps rarely shift enough within
#   a week to change the answer, so re-asking every 2h cycle only burns tokens.
# - batch cap: LLM cost governor — at most this many band candidates per
#   cycle, oldest-first by first_seen so a backlog drains deterministically.
# - flag lookback: only chase ring siblings off RECENTLY flagged (or
#   fast-delisted) listings — this runs every cycle, so incremental coverage
#   is enough and the window bounds the fan-out. Shared by both seed sources.
# - ring condemn cap: a single seed condemns at most this many siblings
#   per cycle — a fan-out governor mirroring the batch cap above; anything
#   beyond it is logged and left for the next cycle rather than mass-hidden.
# - fast delist hours: how young at delist counts as "fast" for the
#   fast-delist ring seed source (settings.fast_delist_hours, see below).

# The stored listings columns needed to rebuild a text-only ParsedListing +
# assemble its ScamContext (no image_urls are stored — contexts are text-only,
# matching the production CLI backend). Order mirrors the unpack in _to_context.
_CANDIDATE_COLS = (
    "l.cl_post_id, l.subarea, l.url, l.title, l.body, l.price, l.beds, l.baths, "
    "l.sqft, l.hood_raw, l.lat, l.lng, l.image_count, l.attrs, l.posted_at, "
    "l.neighborhood_id, l.signature, l.image_hashes"
)


@dataclass
class SweepResult:
    auto_hidden: int = 0       # extreme-tier deterministic hides (hood tier)
    citywide_hidden: int = 0   # extreme-tier deterministic hides (citywide soft-floor band)
    cap_hidden: int = 0        # per-bedroom luxury-cap deterministic hides
    floor_hidden: int = 0      # per-bedroom hard-floor deterministic hides
    narrative_hidden: int = 0  # scam-narrative/contact-tell deterministic hides
    ring_hidden: int = 0       # near-dup siblings condemned (cl_flagged- + fast-delist-seeded)
    llm_reviewed: int = 0      # band candidates sent to the LLM this cycle
    llm_hidden: int = 0        # of those, verdicted scam and hidden
    llm_failopen: int = 0      # of those, fail-opened (gate was blind → degraded)
    exonerated: int = 0        # wrongly hidden listings self-healed this cycle


# --- Pass 2: scam-ring condemnation from CL ground truth --------------------

def _condemn_siblings_of(conn: psycopg.Connection, fid: int, fhood, fprice, fgroup, fsh,
                         group_reason: str, cross_reason: str) -> list[tuple[int, int]]:
    """Fan out from ONE seed row to its still-live near-dup siblings, applying
    both guardrails against over-rotating onto legitimate reposts:
      (a) sharing the seed's repost_group is NOT a flat skip —
          match_repost_group groups CONCURRENT template-farm duplicates the
          same way it chains true SEQUENTIAL relists (persist.match_repost_group
          docstring), so the group's own SHAPE decides: a farm-shaped group
          (rules.is_ring_shaped — concurrent members, >=2 hoods or a
          >FARM_PRICE_SPREAD ask) is condemned as group_reason; a
          relist-shaped group (sequential, one hood, one price) keeps the skip.
      (b) for candidates OUTSIDE the seed's group: it differs in neighborhood
          OR price — same-everything is repost-chain territory (the same ad
          re-posted), not ring evidence; condemned as cross_reason.
    Caps fan-out at settings.ring_condemn_cap per seed (excess logged, not
    hidden, picked up next cycle). group_reason/cross_reason let callers tag
    the condemnation by seed provenance while sharing every other rule.
    Returns (seed_id, hidden_id) pairs."""
    b0, b1, b2, b3 = fingerprint.simhash_bands(fsh)
    # Band-equality prefilter (pigeonhole; lossless for Hamming <= 3), then
    # exact Hamming in Python over the small candidate set.
    siblings = conn.execute(
        "SELECT cl_post_id, neighborhood_id, price, repost_group_id, body_simhash "
        "FROM listings WHERE delisted_at IS NULL AND hidden_at IS NULL "
        "AND body_simhash IS NOT NULL AND cl_post_id <> %s "
        "AND (sh_band0 = %s OR sh_band1 = %s OR sh_band2 = %s OR sh_band3 = %s)",
        (fid, b0, b1, b2, b3),
    ).fetchall()
    group_shape: dict | None = None  # lazy, one lookup per seed
    condemned: list[tuple[int, int]] = []
    fanout = 0
    for sid, shood, sprice, sgroup, ssh in siblings:
        if fingerprint.hamming(ssh, fsh) > fingerprint.BODY_HAMMING_THRESHOLD:
            continue
        if fgroup is not None and sgroup is not None and fgroup == sgroup:
            if group_shape is None:
                group_shape = persist.repost_group_shape(conn, fgroup)
            if not rules.is_ring_shaped(group_shape):
                continue  # relist-shaped: same unit relisted, not a ring
            reason = group_reason
        else:
            if shood == fhood and sprice == fprice:
                continue  # guardrail (b): same-everything → repost chain
            reason = cross_reason
        if fanout >= settings.ring_condemn_cap:
            log.info("scam_ring_fanout_capped", flagged=fid, candidate=sid)
            continue
        for hid in persist.hide_listings(conn, [sid], reason):
            condemned.append((fid, hid))
            fanout += 1
            log.info(reason, flagged=fid, hidden=hid)
    return condemned


def condemn_scam_rings(conn: psycopg.Connection) -> list[tuple[int, int]]:
    """Condemn ACTIVE visible near-dup siblings of two seed sources, unioned:

    Source A — 'cl_flagged' hides: CL's own moderation confirming fraud
    (ground truth). A template FARM reposts that same body as many different
    "units", so a near-dup sibling (simhash Hamming <= threshold) is guilt by
    association. Condemned as 'scam_ring_group' (same-group, farm-shaped) or
    'scam_ring_cl' (cross-group, differs in hood or price) — see
    _condemn_siblings_of for both guardrails.

    Source B — fast-delist AND below-market listings: fast delisting ALONE is
    noisy (most 6-24h delists are legit churn, avg ~$3,000), but fast-delist
    AND below-market is high-precision (307 of 681 fast-delisted 1BRs were
    also below-market). A row delisted within settings.fast_delist_hours of
    COALESCE(posted_at, first_seen), priced under
    BELOW_MARKET_CITYWIDE_FACTOR x a MATURE citywide beds median (bucket
    gated at COMP_CITYWIDE_MIN_SAMPLE, same trimmed CTE the other passes use),
    and carrying a fingerprint, is corroborated enough to seed condemnation of
    its still-live siblings — a scam CL (or our own absence-sweep) removes
    within hours still leaves its fingerprint clones live on the board, so
    this prevents siblings rather than only retro-cleaning the gone row.
    Excludes rows already covered by source A (hidden_reason = 'cl_flagged')
    to avoid double-seeding. Condemned as 'scam_ring_fastdelist' regardless of
    guardrail branch (single reason — keeps the corpus traceable to this seed
    type without the group/cross split source A needs). The seed row itself,
    being already delisted, is never touched.

    Both sources share settings.ring_condemn_cap (fan-out per seed per cycle)
    and settings.cl_flag_lookback_days (recency window: flagged_at / delisted_at
    within this many days — incremental per cycle). Returns (seed_id,
    hidden_id) pairs across both sources."""
    lookback = timedelta(days=settings.cl_flag_lookback_days)
    condemned: list[tuple[int, int]] = []

    flagged = conn.execute(
        "SELECT cl_post_id, neighborhood_id, price, repost_group_id, body_simhash "
        "FROM listings WHERE hidden_reason = 'cl_flagged' "
        "AND hidden_at >= now() - %s AND body_simhash IS NOT NULL",
        (lookback,),
    ).fetchall()
    for fid, fhood, fprice, fgroup, fsh in flagged:
        condemned += _condemn_siblings_of(conn, fid, fhood, fprice, fgroup, fsh,
                                          "scam_ring_group", "scam_ring_cl")

    fast_delisted = conn.execute(
        f"""
        WITH city AS ({comps.citywide_beds_median_cte_trimmed('city_min')})
        SELECT l.cl_post_id, l.neighborhood_id, l.price, l.repost_group_id, l.body_simhash
        FROM listings l JOIN city c ON c.beds = l.beds
        WHERE l.delisted_at IS NOT NULL AND l.delisted_at >= now() - %(lookback)s
          AND l.delisted_at - COALESCE(l.posted_at, l.first_seen) < %(fast_delist)s
          AND l.price IS NOT NULL AND l.price < %(factor)s * c.median
          AND l.body_simhash IS NOT NULL
          AND l.hidden_reason IS DISTINCT FROM 'cl_flagged'
        """,
        {"city_min": COMP_CITYWIDE_MIN_SAMPLE, "lookback": lookback,
         "fast_delist": timedelta(hours=settings.fast_delist_hours),
         "factor": BELOW_MARKET_CITYWIDE_FACTOR},
    ).fetchall()
    for fid, fhood, fprice, fgroup, fsh in fast_delisted:
        condemned += _condemn_siblings_of(conn, fid, fhood, fprice, fgroup, fsh,
                                          "scam_ring_fastdelist", "scam_ring_fastdelist")

    return condemned


# --- Pass 3: LLM re-review of the below-market suspect band -----------------

def _band_candidates(conn: psycopg.Connection) -> list[tuple]:
    """Select ACTIVE visible listings due for LLM re-review, from two sources
    sharing one TTL/cap/ordering governor (skip rows re-reviewed within
    settings.regate_review_ttl_days; cap at settings.regate_batch_cap,
    oldest-first by first_seen so the backlog drains deterministically):

      * below-market band — CURRENT price sits in an ambiguous band, computed
        set-wise against the SAME mature-bucket medians ``regate_below_market``
        uses (the two must stay consistent — both built from the WINSORIZED
        ``comps.hood_beds_median_cte_trimmed`` / ``citywide_beds_median_cte_trimmed``,
        not the plain display CTEs):
          - hood band: the neighborhood x beds bucket is mature and price is in
            (REJECT, AMBIGUOUS) x hood median (below REJECT is already the
            extreme-tier auto-hide's job; above AMBIGUOUS is plainly fine).
          - citywide band: no mature hood bucket, and price is in
            [CITYWIDE_REJECT, CITYWIDE) x a mature citywide beds median (the
            thin-hood fallback ingest uses; below CITYWIDE_REJECT is already
            regate_below_market_citywide's job, mirroring the hood band's own
            lower bound).
      * dup-driven, ANY price — the listing's OWN stored fingerprint is
        farm-shaped-duplicated (same evidence rules.is_farm_shaped /
        persist.body_dup_signal / persist.repost_group_signal look for, but
        computed here as one bulk SQL query over the indexed sh_band*/
        repost_group_id columns instead of looping those per-row signal
        queries over the whole active corpus): body near-dups (band-equality
        prefilter, exact Hamming via bit_count) spanning >=2 hoods or a
        >FARM_PRICE_SPREAD ask, or a repost_group with that same shape. Tagged
        'dup_corroborated_review' (distinct from the price-band tags) so a
        template-farm listing sitting at a plausible price still gets a
        second look, and its verdict is attributable to this source."""
    return conn.execute(
        f"""
        WITH hood AS ({comps.hood_beds_median_cte_trimmed('comp_min')}),
        city AS ({comps.citywide_beds_median_cte_trimmed('city_min')}),
        body_dup AS (
          SELECT a.cl_post_id AS pid
          FROM listings a
          JOIN listings b ON a.cl_post_id <> b.cl_post_id
            AND (a.sh_band0 = b.sh_band0 OR a.sh_band1 = b.sh_band1
                 OR a.sh_band2 = b.sh_band2 OR a.sh_band3 = b.sh_band3)
            AND bit_count((a.body_simhash # b.body_simhash)::bit(64)) <= %(hamming)s
          WHERE a.delisted_at IS NULL AND a.hidden_at IS NULL AND a.body_simhash IS NOT NULL
            AND b.delisted_at IS NULL AND b.hidden_at IS NULL AND b.body_simhash IS NOT NULL
          GROUP BY a.cl_post_id
          HAVING count(DISTINCT b.neighborhood_id) >= 2
              OR max(b.price) - min(b.price) > %(farm_spread)s
        ),
        repost_shape AS (
          SELECT repost_group_id, count(*) AS n,
                 count(DISTINCT neighborhood_id) AS n_hoods,
                 max(price) - min(price) AS price_spread
          FROM listings
          WHERE delisted_at IS NULL AND hidden_at IS NULL AND repost_group_id IS NOT NULL
          GROUP BY repost_group_id
        ),
        repost_dup AS (
          SELECT l2.cl_post_id AS pid
          FROM listings l2 JOIN repost_shape rs ON rs.repost_group_id = l2.repost_group_id
          WHERE rs.n > 1 AND (rs.n_hoods >= 2 OR rs.price_spread > %(farm_spread)s)
        ),
        dup_ids AS (SELECT pid FROM body_dup UNION SELECT pid FROM repost_dup)
        SELECT {_CANDIDATE_COLS}, l.first_seen,
               CASE WHEN h.neighborhood_id IS NOT NULL
                      AND l.price >  %(reject)s * h.median
                      AND l.price <  %(ambiguous)s * h.median
                    THEN 'below_market_review'
                    WHEN h.neighborhood_id IS NULL AND c.beds IS NOT NULL
                      AND l.price >= %(citywide_reject)s * c.median
                      AND l.price <  %(citywide)s * c.median
                    THEN 'below_market_citywide'
                    ELSE 'dup_corroborated_review' END,
               CASE WHEN h.neighborhood_id IS NOT NULL THEN h.median ELSE c.median END
        FROM listings l
        LEFT JOIN hood h ON h.neighborhood_id = l.neighborhood_id AND h.beds = l.beds
        LEFT JOIN city c ON c.beds = l.beds
        LEFT JOIN dup_ids d ON d.pid = l.cl_post_id
        WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL AND l.price IS NOT NULL
          AND (l.llm_regated_at IS NULL OR l.llm_regated_at < now() - %(ttl)s)
          AND (
                (h.neighborhood_id IS NOT NULL
                   AND l.price >  %(reject)s * h.median
                   AND l.price <  %(ambiguous)s * h.median)
             OR (h.neighborhood_id IS NULL AND c.beds IS NOT NULL
                   AND l.price >= %(citywide_reject)s * c.median
                   AND l.price <  %(citywide)s * c.median)
             OR d.pid IS NOT NULL
          )
        ORDER BY l.first_seen ASC
        LIMIT %(cap)s
        """,
        {
            "comp_min": COMP_MIN_SAMPLE, "city_min": COMP_CITYWIDE_MIN_SAMPLE,
            "reject": BELOW_MARKET_REJECT_FACTOR,
            "ambiguous": BELOW_MARKET_AMBIGUOUS_FACTOR,
            "citywide_reject": BELOW_MARKET_CITYWIDE_REJECT_FACTOR,
            "citywide": BELOW_MARKET_CITYWIDE_FACTOR,
            "ttl": timedelta(days=settings.regate_review_ttl_days),
            "cap": settings.regate_batch_cap,
            "hamming": fingerprint.BODY_HAMMING_THRESHOLD,
            "farm_spread": FARM_PRICE_SPREAD,
        },
    ).fetchall()


def _to_context(conn: psycopg.Connection, row: tuple):
    """Rebuild a text-only ScamContext from a stored candidate row. The rule is
    forced to the matching band code as 'ambiguous' so build_scam_context runs
    the corpus dup/repost queries and the batched gate routes it to the LLM.
    median is NULL for a 'dup_corroborated_review' row with no mature comp
    bucket (it entered on dup shape, not price) — comp is None in that case."""
    (pid, subarea, url, title, body, price, beds, baths, sqft, hood_raw, lat,
     lng, image_count, attrs, posted_at, _nid, signature, image_hashes,
     _first_seen, band, median) = row
    listing = ParsedListing(
        cl_post_id=pid, subarea=subarea, url=url, title=title, body=body,
        price=price, beds=beds, baths=float(baths) if baths is not None else None,
        sqft=sqft, hood_raw=hood_raw, lat=lat, lng=lng,
        image_count=image_count or 0, attrs=attrs or {}, posted_at=posted_at)
    comp = (rules.Comp(round(median), is_citywide=(band == "below_market_citywide"))
            if median is not None else None)
    rule = rules.RuleResult("ambiguous", band)
    return persist.build_scam_context(conn, listing, comp, rule,
                                      signature=signature, image_hashes=image_hashes)


def _lowconf_fast_reentry(verdict, first_seen: datetime) -> bool:
    """True if a low-confidence 'clean' verdict should skip the TTL stamp so the
    row re-enters review next cycle instead of waiting regate_review_ttl_days
    (DESIGN §5: a shaky clean deserves another look sooner than a confident one).

    Churn guard: only within one TTL window of the listing's first_seen — reuses
    that existing column rather than adding a review-count column. A listing
    still sitting at low confidence after a full TTL window has had ample fast
    re-looks already; from there it falls back to the normal stamped cadence,
    bounding the worst case to ~one TTL period of extra per-cycle LLM calls."""
    if verdict.confidence is None or verdict.confidence >= settings.scam_lowconf_threshold:
        return False
    age = datetime.now(timezone.utc) - first_seen
    return age < timedelta(days=settings.regate_review_ttl_days)


def llm_band_review(conn: psycopg.Connection, backend) -> tuple[int, int, int]:
    """Re-review the below-market suspect band with ONE batched LLM call. Scam
    verdicts soft-hide (reason = the LLM's own reason_code). Real verdicts (scam
    or clean) stamp llm_regated_at so they hold for the TTL; fail-open verdicts
    (gate was blind) are NOT stamped, so an LLM outage can't defer their real
    re-review by the full 7-day TTL — they re-enter next cycle once the LLM
    recovers. Low-confidence clean verdicts are likewise left unstamped (see
    _lowconf_fast_reentry) until the churn guard kicks in. Returns
    (reviewed, hidden, failopen)."""
    rows = _band_candidates(conn)
    if not rows:
        return 0, 0, 0
    first_seen_by_id = {r[0]: r[-3] for r in rows}  # band, median trail; first_seen before them
    verdicts = gate.classify_batch([_to_context(conn, r) for r in rows], backend)
    reviewed_ids = [r[0] for r in rows]
    by_reason: dict[str, list[int]] = defaultdict(list)
    stamp_ids: list[int] = []
    failopen = 0
    for post_id, verdict in zip(reviewed_ids, verdicts):
        if verdict.decision == "reject":
            by_reason[verdict.reason_code].append(post_id)
            stamp_ids.append(post_id)
        elif verdict.reason_code == gate.FAILOPEN_REASON:
            failopen += 1  # blind verdict — leave unstamped for prompt re-review
        elif _lowconf_fast_reentry(verdict, first_seen_by_id[post_id]):
            pass  # shaky clean, still within the fast-reentry window — no stamp
        else:
            stamp_ids.append(post_id)  # confident clean (or guard expired) → TTL
    hidden = 0
    for reason, ids in by_reason.items():
        hidden += len(persist.hide_listings(conn, ids, reason))
    if stamp_ids:
        conn.execute(
            "UPDATE listings SET llm_regated_at = now() WHERE cl_post_id = ANY(%s)",
            (stamp_ids,),
        )
    return len(reviewed_ids), hidden, failopen


# --- Pass 4: auto-exoneration -----------------------------------------------

# LLM/band exoneration bar: a 'live' recheck outcome must hold this long past
# hidden_at to count as positive innocence evidence. Deliberately shorter than
# api.queries.WRONGFUL_HIDE_PROOF_DAYS (30) -- this is a proactive self-heal,
# not the stricter audit-metric proof bar (DESIGN §6): the two needn't agree.
EXONERATION_INNOCENCE_DAYS = 21


def exonerate_hidden(conn: psycopg.Connection) -> list[int]:
    """Reason-aware self-heal for wrongly hidden listings (DESIGN §6): blocking
    a real listing is as bad as missing a scam, but a scammer's post also stays
    live until flagged, so this only ever acts on POSITIVE proof the hide's own
    basis is gone -- never on absence of evidence:
      - 'below_market_scam' (the extreme-tier hood-tier auto-hide): the hide's
        basis IS the price fact, so recompute it against the current mature,
        deduped comp median (persist.comp_median -- same helper regate_below_
        market and ingest use, so the threshold can't drift). Gone the moment
        the ask is no longer <= BELOW_MARKET_REJECT_FACTOR x a trustworthy
        hood median; a bucket gone thin or citywide-fallback counts as gone
        too (neither ever hood-tier auto-hides in the first place).
      - 'below_market_citywide_scam' (the extreme-tier CITYWIDE soft-floor
        auto-hide, regate_below_market_citywide): same treatment against the
        wider citywide median -- recompute via persist.comp_median with
        neighborhood_id forced None (bypasses the hood branch, matching the
        pass's own citywide-only basis) and clear once the ask is no longer
        < BELOW_MARKET_CITYWIDE_REJECT_FACTOR x the current citywide median,
        or the citywide bucket itself has gone thin (never auto-hides then).
      - 'above_price_cap' (the luxury-ceiling auto-hide): same treatment --
        the hide's basis is the price/beds fact, recomputed via the same
        rules.luxury_price_cap regate_over_cap and the ingest gate use.
        Staying merely 'live' on CL is never proof here (an ultra-luxury
        listing is never fraudulent, so it'll sit there live forever) --
        only a price that has genuinely dropped back under its cap clears it.
      - 'below_price_floor' (the hard-floor auto-hide): same treatment --
        the hide's basis is the price/beds fact, recomputed via the same
        rules.price_floor regate_below_floor and the ingest gate use.
        Staying merely 'live' on CL is never proof here (a scam-bait listing
        just sits there live forever) -- only a price that has genuinely
        risen back to/above its floor clears it.
      - everything else (LLM/band hides): positive innocence only -- a 'live'
        hidden-recheck outcome held for >= EXONERATION_INNOCENCE_DAYS past
        hidden_at. An 'expired'/'gone_404' outcome, or none yet, is the
        ABSENCE of evidence (a patient scammer just never got flagged) and
        never unhides.
    persist.exoneration_candidates already excludes cl_flagged/scam_ring_*
    (ground truth) and any row ever recheck-confirmed 'flagged', regardless of
    reason. Capped at settings.exoneration_cap/cycle (a misconfigured criterion
    must not mass-resurrect); persist.exonerate's exonerated_at is a permanent
    flap guard, so a row is auto-exonerated at most once ever -- if new
    evidence re-hides it later, it stays hidden. Returns exonerated ids."""
    winners: list[int] = []
    for pid, reason, hidden_at, outcome, rechecked_at, nid, beds, price \
            in persist.exoneration_candidates(conn):
        if reason == BELOW_MARKET_SCAM_REASON:
            if price is None or beds is None:
                continue  # can't recompute without both; leave hidden
            comp = persist.comp_median(conn, nid, beds, COMP_MIN_SAMPLE,
                                       COMP_CITYWIDE_MIN_SAMPLE)
            cleared = (comp is None or comp.is_citywide
                      or price > BELOW_MARKET_REJECT_FACTOR * comp.median)
        elif reason == BELOW_MARKET_CITYWIDE_SCAM_REASON:
            if price is None or beds is None:
                continue  # can't recompute without both; leave hidden
            comp = persist.comp_median(conn, None, beds, COMP_MIN_SAMPLE,
                                       COMP_CITYWIDE_MIN_SAMPLE)
            cleared = (comp is None
                      or price >= BELOW_MARKET_CITYWIDE_REJECT_FACTOR * comp.median)
        elif reason == rules.ABOVE_PRICE_CAP_REASON:
            if price is None:
                continue  # can't recompute without it; leave hidden
            cleared = price <= rules.luxury_price_cap(beds)
        elif reason == rules.BELOW_PRICE_FLOOR_REASON:
            if price is None:
                continue  # can't recompute without it; leave hidden
            cleared = price >= rules.price_floor(beds)
        else:
            cleared = (outcome == "live" and rechecked_at is not None
                      and rechecked_at >= hidden_at
                          + timedelta(days=EXONERATION_INNOCENCE_DAYS))
        if not cleared:
            continue
        winners.append(pid)
        if len(winners) >= settings.exoneration_cap:
            break
    persist.exonerate(conn, winners)
    for pid in winners:
        log.info("exonerated", post_id=pid)
    return winners


# --- Orchestrator ----------------------------------------------------------

def run_sweep(conn: psycopg.Connection, backend) -> SweepResult:
    """Cheapest-first: extreme-tier auto-hide, then ring condemnation, then the
    LLM band review — so the LLM never re-reviews a row the free passes hid.
    Auto-exoneration runs last (see module docstring for why order is safe)."""
    auto = persist.regate_below_market(conn)
    citywide = persist.regate_below_market_citywide(conn)
    cap = persist.regate_over_cap(conn)
    floor = persist.regate_below_floor(conn)
    narrative = persist.regate_narrative(conn)
    ring = condemn_scam_rings(conn)
    reviewed, llm_hidden, llm_failopen = llm_band_review(conn, backend)
    exonerated = exonerate_hidden(conn)
    return SweepResult(auto_hidden=len(auto), citywide_hidden=len(citywide),
                       cap_hidden=len(cap), floor_hidden=len(floor),
                       narrative_hidden=len(narrative),
                       ring_hidden=len(ring), llm_reviewed=reviewed, llm_hidden=llm_hidden,
                       llm_failopen=llm_failopen, exonerated=len(exonerated))
