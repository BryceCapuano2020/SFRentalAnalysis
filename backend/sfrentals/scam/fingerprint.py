"""Content fingerprints for corpus-level scam detection (DESIGN §5/6).

Scam rings repost the same template body and the same stolen photos across
different neighborhoods and prices. Per-listing text rules can't see that;
these fingerprints — a 64-bit simhash of the body and perceptual dhashes of the
listing photos — are stored as SIGNALS so a later gate can flag near-dups.

Hashing is stdlib-only (hashlib); Pillow is used solely to decode images.
"""
from __future__ import annotations

import hashlib
import io
import re
import struct

from ..models import ParsedListing
from ..scraper import repost
from . import rules
from .context import ScamContext

_TOKEN_RE = re.compile(r"[a-z]+")  # lowercase alpha only: drops punctuation & digit-only tokens
MIN_TOKENS = 20  # bodies shorter than this are too generic to fingerprint meaningfully
BODY_HAMMING_THRESHOLD = 3  # near-dup body distance for the dup-signal query

_MASK64 = (1 << 64) - 1


# Postgres bigint is SIGNED 64-bit; simhash/dhash are unsigned. All conversion
# between the two representations lives here (two's complement wrap via struct).
def _to_signed(u: int) -> int:
    return struct.unpack("<q", struct.pack("<Q", u & _MASK64))[0]


def _to_unsigned(s: int) -> int:
    return s & _MASK64


def simhash64(text: str) -> int | None:
    """64-bit simhash over normalized unigram tokens; signed for bigint storage.

    Unigrams (not shingles): rental copy is short and reposts routinely reorder
    sentences, so an order-invariant token set is more robust while the near-dup
    threshold (<=3) still separates edits from genuinely different listings.
    Returns None for bodies under MIN_TOKENS tokens (too short to fingerprint)."""
    tokens = _TOKEN_RE.findall((text or "").lower())
    if len(tokens) < MIN_TOKENS:
        return None
    vec = [0] * 64
    for tok in tokens:
        h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
        for i in range(64):
            vec[i] += 1 if (h >> i) & 1 else -1
    out = 0
    for i in range(64):
        if vec[i] > 0:
            out |= 1 << i
    return _to_signed(out)


def dhash64(image_bytes: bytes) -> int | None:
    """8x9 -> 64-bit difference hash (grayscale, adjacent-pixel comparison);
    signed for bigint storage. Returns None on any decode failure."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(image_bytes)).convert("L").resize((9, 8))
        px = img.load()
    except Exception:  # noqa: BLE001 — any Pillow/decode error is non-fatal
        return None
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if px[col, row] > px[col + 1, row] else 0)
    return _to_signed(bits)


def hamming(a: int, b: int) -> int:
    """Bit distance over the unsigned 64-bit pattern (sign-agnostic)."""
    return bin((a ^ b) & _MASK64).count("1")


def simhash_bands(sh: int) -> tuple[int, int, int, int]:
    """The four 16-bit bands of a (signed) simhash, matching the SQL sh_band*
    generated columns. Pigeonhole: two hashes within Hamming 3 must share >=1
    band, so a band-equality match is a lossless prefilter for exact hamming."""
    u = _to_unsigned(sh)
    return tuple((u >> (16 * k)) & 0xFFFF for k in range(4))  # type: ignore[return-value]


# --- BATCH-LOCAL DUPLICATE DETECTION (same-cycle template-farm twins) ------
#
# persist.build_scam_context's corpus queries (body_dup_signal/image_dup_signal/
# repost_group_signal) only see already-PERSISTED rows -- but persistence
# happens after the whole cycle is gated (scraper/pipeline.py::_gather runs
# before _persist_cycle). Two template-farm twins arriving in the SAME cycle
# therefore never see each other there: neither is in the DB yet when the
# other's context is built. This pass fills that gap with a pure in-memory
# scan over the cycle's own parsed listings, using the fingerprints _gather
# already has in hand.

BatchEntry = tuple[int, int | None, list[int], str | None]  # (post_id, body_simhash, image_hashes, repost_sig)


def cluster_batch(entries: list[BatchEntry]) -> list[list[int]]:
    """Union-find over ONE cycle's (post_id, body_simhash, image_hashes,
    repost_signature) entries. Two entries join a cluster on ANY of: near-dup
    body (Hamming <= BODY_HAMMING_THRESHOLD, banded first -- pigeonhole means a
    match must share >=1 band, mirroring body_dup_signal's SQL prefilter so
    this doesn't degrade to a full O(n^2) hamming scan), a shared image dhash,
    or a matching repost signature (scraper.repost.matches). n is tens per
    cycle, so the image/repost checks are a plain pairwise scan. Singleton
    clusters are dropped -- only groups of >=2 are returned."""
    ids = [pid for pid, *_ in entries]
    parent = {pid: pid for pid in ids}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # Banded body-simhash prefilter, then exact hamming over same-band pairs.
    buckets: dict[tuple[int, int], list[int]] = {}
    sh_by_id: dict[int, int] = {}
    for pid, sh, _imgs, _sig in entries:
        if sh is None:
            continue
        sh_by_id[pid] = sh
        for band_idx, band in enumerate(simhash_bands(sh)):
            buckets.setdefault((band_idx, band), []).append(pid)
    checked: set[tuple[int, int]] = set()
    for members in buckets.values():
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                pair = (a, b) if a < b else (b, a)
                if pair in checked:
                    continue
                checked.add(pair)
                if hamming(sh_by_id[a], sh_by_id[b]) <= BODY_HAMMING_THRESHOLD:
                    union(a, b)

    img_by_id = {pid: set(imgs) for pid, _sh, imgs, _sig in entries if imgs}
    sig_by_id = {pid: sig for pid, _sh, _imgs, sig in entries if sig}
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            if a in img_by_id and b in img_by_id and img_by_id[a] & img_by_id[b]:
                union(a, b)
            elif (a in sig_by_id and b in sig_by_id
                    and repost.matches(sig_by_id[a], sig_by_id[b])):
                union(a, b)

    clusters: dict[int, list[int]] = {}
    for pid in ids:
        clusters.setdefault(find(pid), []).append(pid)
    return [members for members in clusters.values() if len(members) > 1]


def demote_batch_duplicates(parsed_list: list[ParsedListing], contexts: list[ScamContext],
                            hoods: dict[int, int | None], sigs: dict[int, str | None],
                            img_hashes: dict[int, list[int]]) -> None:
    """Batch-local twin of persist.build_scam_context's DB-side demotion (see
    scam/rules.py's FARM_PRICE_SPREAD comment): cluster this cycle's parsed
    listings (cluster_batch), then farm-shape-test each multi-member cluster
    with the SAME predicate as the DB path (rules.is_farm_shaped) -- a cluster
    spanning >=2 neighborhoods or a >FARM_PRICE_SPREAD ask demotes every
    still-PASS member to ambiguous ('batch_dup'); a same-hood, same-price
    cluster (e.g. a PM posting identical same-priced units in one building)
    stays pass. A row the DB path already demoted (rule.decision != 'pass') is
    left untouched, so this can only ever demote, never clobber a reason code.
    Mutates ``contexts`` in place."""
    ctx_by_id = {c.listing.cl_post_id: c for c in contexts}
    price_by_id = {p.cl_post_id: p.price for p in parsed_list}
    entries: list[BatchEntry] = [
        (p.cl_post_id, simhash64(p.body or ""), img_hashes.get(p.cl_post_id, []),
         sigs.get(p.cl_post_id))
        for p in parsed_list
    ]
    for cluster in cluster_batch(entries):
        member_hoods = {hoods.get(pid) for pid in cluster if hoods.get(pid) is not None}
        prices = [price_by_id[pid] for pid in cluster if price_by_id.get(pid) is not None]
        spread = (max(prices) - min(prices)) if prices else 0
        signal = {"n_matches": len(cluster) - 1, "n_distinct_hoods": len(member_hoods),
                  "price_spread": spread}
        if not rules.is_farm_shaped(signal, {}, {}):
            continue  # same-hood, same-price cluster -- legit, not a farm
        for pid in cluster:
            ctx = ctx_by_id[pid]
            if ctx.rule.decision != "pass":
                continue  # already reject or DB-demoted ambiguous -- don't clobber
            ctx.rule = rules.RuleResult("ambiguous", "batch_dup")
            ctx.batch_dup = signal
