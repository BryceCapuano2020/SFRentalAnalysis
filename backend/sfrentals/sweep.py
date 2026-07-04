"""Per-cycle second-look sweep (DESIGN §5 gap fix).

The ingest gate judges each listing ONCE, against whatever comps existed that
day. But comps mature, Craigslist's own moderation flags arrive, and dup
clusters grow — evidence the day-one verdict never saw. This sweep re-judges
already-accepted listings against that fresh evidence, in three passes ordered
cheapest-first so the expensive LLM never re-reviews a row a cheaper pass hid:

1. Extreme-tier auto-hide  — persist.regate_below_market (<=25% of a mature hood
   median; deterministic, free).
2. Scam-ring condemnation  — near-dup siblings of CL-flagged (ground-truth) scams
   (simhash band match; free).
3. LLM band re-review      — the ambiguous below-market band, one batched call,
   rate-limited by a 7-day per-listing TTL and a per-cycle cap.

Orchestration lives here (pipeline.py just calls ``run_sweep``); the pure DB
primitives it composes live in persist.py.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

import psycopg
import structlog

from . import persist
from .models import ParsedListing
from .scam import fingerprint, gate, rules
from .scam.rules import (BELOW_MARKET_AMBIGUOUS_FACTOR,
                         BELOW_MARKET_CITYWIDE_FACTOR,
                         BELOW_MARKET_REJECT_FACTOR, COMP_CITYWIDE_MIN_SAMPLE,
                         COMP_MIN_SAMPLE)

log = structlog.get_logger(__name__)

# A clean (or fail-open) LLM verdict holds this long before the listing is
# eligible for re-review — the price/comps rarely shift enough within a week to
# change the answer, so re-asking every 2h cycle only burns tokens.
REGATE_REVIEW_TTL = timedelta(days=7)
# LLM cost governor: at most this many band candidates per cycle, oldest-first
# by first_seen so a backlog drains deterministically (never starves old rows).
REGATE_BATCH_CAP = 20
# Only chase ring siblings off RECENTLY flagged listings: this runs every cycle,
# so incremental coverage is enough and a 14-day window bounds the fan-out.
CL_FLAG_LOOKBACK = timedelta(days=14)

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
    auto_hidden: int = 0       # extreme-tier deterministic hides
    ring_hidden: int = 0       # CL-flagged near-dup siblings condemned
    llm_reviewed: int = 0      # band candidates sent to the LLM this cycle
    llm_hidden: int = 0        # of those, verdicted scam and hidden
    llm_failopen: int = 0      # of those, fail-opened (gate was blind → degraded)


# --- Pass 2: scam-ring condemnation from CL ground truth --------------------

def condemn_scam_rings(conn: psycopg.Connection) -> list[tuple[int, int]]:
    """Condemn ACTIVE visible near-dup siblings of Craigslist-flagged scams.

    A 'cl_flagged' hide is CL's own moderation confirming fraud (ground truth).
    A template FARM reposts that same body as many different "units", so a
    near-dup sibling (simhash Hamming <= threshold) is guilt by association —
    with two guardrails against over-rotating onto legitimate reposts:
      (a) NOT the flagged post's repost_group — same group is plausibly the same
          unit legitimately relisted, not a ring; and
      (b) it differs in neighborhood OR price — same-everything is repost-chain
          territory (the same ad re-posted), not ring evidence.
    Bounded to listings flagged within CL_FLAG_LOOKBACK (incremental per cycle).
    Returns (flagged_id, hidden_id) pairs."""
    flagged = conn.execute(
        "SELECT cl_post_id, neighborhood_id, price, repost_group_id, body_simhash "
        "FROM listings WHERE hidden_reason = 'cl_flagged' "
        "AND hidden_at >= now() - %s AND body_simhash IS NOT NULL",
        (CL_FLAG_LOOKBACK,),
    ).fetchall()
    condemned: list[tuple[int, int]] = []
    for fid, fhood, fprice, fgroup, fsh in flagged:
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
        for sid, shood, sprice, sgroup, ssh in siblings:
            if fingerprint.hamming(ssh, fsh) > fingerprint.BODY_HAMMING_THRESHOLD:
                continue
            if fgroup is not None and sgroup is not None and fgroup == sgroup:
                continue  # guardrail (a): same unit relisted, not a ring
            if shood == fhood and sprice == fprice:
                continue  # guardrail (b): same-everything → repost chain
            for hid in persist.hide_listings(conn, [sid], "scam_ring_cl"):
                condemned.append((fid, hid))
                log.info("scam_ring_cl", flagged=fid, hidden=hid)
    return condemned


# --- Pass 3: LLM re-review of the below-market suspect band -----------------

def _band_candidates(conn: psycopg.Connection) -> list[tuple]:
    """Select ACTIVE visible listings whose CURRENT price now sits in an
    ambiguous below-market band, computed set-wise against the SAME mature-bucket
    medians ``regate_below_market`` uses (the two must stay consistent):

      * hood band  — the listing's neighborhood x beds bucket is mature and price
        is in (REJECT, AMBIGUOUS) x hood median: below REJECT is already the
        extreme-tier auto-hide's job, above AMBIGUOUS is plainly fine.
      * citywide band — no mature hood bucket, and price < CITYWIDE x a mature
        citywide beds median (the thin-hood fallback the ingest rules use).

    Skips rows re-reviewed within REGATE_REVIEW_TTL; caps at REGATE_BATCH_CAP,
    oldest-first by first_seen so the backlog drains deterministically."""
    return conn.execute(
        f"""
        WITH hood AS (
          SELECT neighborhood_id, beds,
                 percentile_cont(0.5) WITHIN GROUP (ORDER BY price) AS median
          FROM listings
          WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL
            AND neighborhood_id IS NOT NULL AND beds IS NOT NULL
          GROUP BY neighborhood_id, beds
          HAVING count(*) >= %(comp_min)s
        ),
        city AS (
          SELECT beds,
                 percentile_cont(0.5) WITHIN GROUP (ORDER BY price) AS median
          FROM listings
          WHERE delisted_at IS NULL AND hidden_at IS NULL AND price IS NOT NULL
            AND beds IS NOT NULL
          GROUP BY beds
          HAVING count(*) >= %(city_min)s
        )
        SELECT {_CANDIDATE_COLS},
               CASE WHEN h.neighborhood_id IS NOT NULL
                    THEN 'below_market_review' ELSE 'below_market_citywide' END,
               CASE WHEN h.neighborhood_id IS NOT NULL THEN h.median ELSE c.median END
        FROM listings l
        LEFT JOIN hood h ON h.neighborhood_id = l.neighborhood_id AND h.beds = l.beds
        LEFT JOIN city c ON c.beds = l.beds
        WHERE l.delisted_at IS NULL AND l.hidden_at IS NULL AND l.price IS NOT NULL
          AND (l.llm_regated_at IS NULL OR l.llm_regated_at < now() - %(ttl)s)
          AND (
                (h.neighborhood_id IS NOT NULL
                   AND l.price >  %(reject)s * h.median
                   AND l.price <  %(ambiguous)s * h.median)
             OR (h.neighborhood_id IS NULL AND c.beds IS NOT NULL
                   AND l.price < %(citywide)s * c.median)
          )
        ORDER BY l.first_seen ASC
        LIMIT %(cap)s
        """,
        {
            "comp_min": COMP_MIN_SAMPLE, "city_min": COMP_CITYWIDE_MIN_SAMPLE,
            "reject": BELOW_MARKET_REJECT_FACTOR,
            "ambiguous": BELOW_MARKET_AMBIGUOUS_FACTOR,
            "citywide": BELOW_MARKET_CITYWIDE_FACTOR,
            "ttl": REGATE_REVIEW_TTL, "cap": REGATE_BATCH_CAP,
        },
    ).fetchall()


def _to_context(conn: psycopg.Connection, row: tuple):
    """Rebuild a text-only ScamContext from a stored candidate row. The rule is
    forced to the matching band code as 'ambiguous' so build_scam_context runs
    the corpus dup/repost queries and the batched gate routes it to the LLM."""
    (pid, subarea, url, title, body, price, beds, baths, sqft, hood_raw, lat,
     lng, image_count, attrs, posted_at, _nid, signature, image_hashes,
     band, median) = row
    listing = ParsedListing(
        cl_post_id=pid, subarea=subarea, url=url, title=title, body=body,
        price=price, beds=beds, baths=float(baths) if baths is not None else None,
        sqft=sqft, hood_raw=hood_raw, lat=lat, lng=lng,
        image_count=image_count or 0, attrs=attrs or {}, posted_at=posted_at)
    comp = rules.Comp(round(median), is_citywide=(band == "below_market_citywide"))
    rule = rules.RuleResult("ambiguous", band)
    return persist.build_scam_context(conn, listing, comp, rule,
                                      signature=signature, image_hashes=image_hashes)


def llm_band_review(conn: psycopg.Connection, backend) -> tuple[int, int, int]:
    """Re-review the below-market suspect band with ONE batched LLM call. Scam
    verdicts soft-hide (reason = the LLM's own reason_code). Real verdicts (scam
    or clean) stamp llm_regated_at so they hold for the TTL; fail-open verdicts
    (gate was blind) are NOT stamped, so an LLM outage can't defer their real
    re-review by the full 7-day TTL — they re-enter next cycle once the LLM
    recovers. Returns (reviewed, hidden, failopen)."""
    rows = _band_candidates(conn)
    if not rows:
        return 0, 0, 0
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
        else:
            stamp_ids.append(post_id)  # real clean verdict → hold for the TTL
    hidden = 0
    for reason, ids in by_reason.items():
        hidden += len(persist.hide_listings(conn, ids, reason))
    if stamp_ids:
        conn.execute(
            "UPDATE listings SET llm_regated_at = now() WHERE cl_post_id = ANY(%s)",
            (stamp_ids,),
        )
    return len(reviewed_ids), hidden, failopen


# --- Orchestrator ----------------------------------------------------------

def run_sweep(conn: psycopg.Connection, backend) -> SweepResult:
    """Cheapest-first: extreme-tier auto-hide, then ring condemnation, then the
    LLM band review — so the LLM never re-reviews a row the free passes hid."""
    auto = persist.regate_below_market(conn)
    ring = condemn_scam_rings(conn)
    reviewed, llm_hidden, llm_failopen = llm_band_review(conn, backend)
    return SweepResult(auto_hidden=len(auto), ring_hidden=len(ring),
                       llm_reviewed=reviewed, llm_hidden=llm_hidden,
                       llm_failopen=llm_failopen)
