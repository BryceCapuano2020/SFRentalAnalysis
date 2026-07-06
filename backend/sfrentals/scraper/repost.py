"""Repost signature = geohash(lat/lng) + simhash(title+body) (DESIGN §4).

Same physical unit relisted under a new post id shares a repost_group_id when
its geohash prefix matches and its simhash is within a small Hamming distance
of a recent (<=90d) delisted listing, AND plausible_relist() agrees the two
rows could be the same unit (beds match; price within MAX_PRICE_RATIO) --
the body/location match alone false-merges a property manager's shared
multi-unit template. Stdlib-only; no geo/hash deps.
"""
from __future__ import annotations

import hashlib
import re

_BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"
_TOKEN_RE = re.compile(r"[a-z0-9]+")
GEOHASH_PRECISION = 7  # ~150m cell
# 64-bit simhash over short rental copy: edited reposts land <=~10, genuinely
# different units at the same geohash land >=~24, so 12 separates cleanly.
HAMMING_THRESHOLD = 12
# The Hamming gate alone assumes distinct units use distinct copy -- false for
# a property manager's shared multi-unit template. beds/price are the
# distinctness backstop: a relisted unit keeps its bed count, and even a price
# cut/bump stays within a plausible multiple of itself. 2x is calibrated to
# the clearly-distinct case (e.g. a studio vs. a large unit in the same
# building) -- comfortably above any real repost's price change, so it never
# rejects a legitimate cut/bump, only genuinely different units.
MAX_PRICE_RATIO = 2.0


def geohash(lat: float, lng: float, precision: int = GEOHASH_PRECISION) -> str:
    lat_range, lng_range = [-90.0, 90.0], [-180.0, 180.0]
    bits, ch, even, out = 0, 0, True, []
    while len(out) < precision:
        if even:
            mid = sum(lng_range) / 2
            if lng >= mid:
                ch = (ch << 1) | 1
                lng_range[0] = mid
            else:
                ch <<= 1
                lng_range[1] = mid
        else:
            mid = sum(lat_range) / 2
            if lat >= mid:
                ch = (ch << 1) | 1
                lat_range[0] = mid
            else:
                ch <<= 1
                lat_range[1] = mid
        even = not even
        bits += 1
        if bits == 5:
            out.append(_BASE32[ch])
            bits, ch = 0, 0
    return "".join(out)


def simhash_core(tokens: list[str], bits: int = 64) -> int:
    """Shared simhash accumulation: blake2b-hash each token, majority-vote each
    bit across tokens. Returns the raw unsigned ``bits``-bit value (0 for no
    tokens). Callers own tokenization, minimum-token gates, and sign
    conversion -- this is the one place the two simhash flavors (repost's
    unsigned signature, scam.fingerprint's signed bigint) can't diverge.
    """
    if not tokens:
        return 0
    vec = [0] * bits
    for tok in tokens:
        h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
        for i in range(bits):
            vec[i] += 1 if (h >> i) & 1 else -1
    out = 0
    for i in range(bits):
        if vec[i] > 0:
            out |= 1 << i
    return out


def simhash(text: str, bits: int = 64) -> int:
    tokens = _TOKEN_RE.findall((text or "").lower())
    return simhash_core(tokens, bits)


def signature(lat: float | None, lng: float | None, title: str, body: str | None) -> str | None:
    """Return 'geohash:simhashhex', or None when coordinates are unavailable."""
    if lat is None or lng is None:
        return None
    return f"{geohash(lat, lng)}:{simhash((title or '') + ' ' + (body or '')):016x}"


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def matches(sig_a: str, sig_b: str, threshold: int = HAMMING_THRESHOLD) -> bool:
    """True when two signatures share a geohash cell and near-identical simhash."""
    try:
        gh_a, sh_a = sig_a.split(":")
        gh_b, sh_b = sig_b.split(":")
    except (AttributeError, ValueError):
        return False
    if gh_a != gh_b:
        return False
    return hamming(int(sh_a, 16), int(sh_b, 16)) <= threshold


def plausible_relist(price_a: int | None, beds_a: int | None,
                     price_b: int | None, beds_b: int | None) -> bool:
    """Distinctness backstop applied ON TOP OF matches(): same-unit relists
    keep their bed count and stay within MAX_PRICE_RATIO of their own price,
    including cuts/bumps.

    beds: known values must agree; two unknowns still match (neither side
    contradicts the other, so grouping them can't bridge two different
    units). Exactly one side unknown is treated as a MISMATCH, not a pass --
    permissive-on-partial-data used to let a single beds-unparsed listing
    bridge two genuinely different bed-count clusters into one
    repost_group_id (Finding D2: 24% of groups blended two physical units).
    This can fragment a small share of legit relists where beds parsing
    flaked on exactly one side, but that's the safe direction to err.

    price: missing on either side proves nothing, so it stays permissive."""
    if (beds_a is None) != (beds_b is None):
        return False
    if beds_a is not None and beds_a != beds_b:
        return False
    if price_a and price_b:
        lo, hi = sorted((price_a, price_b))
        if lo > 0 and hi / lo > MAX_PRICE_RATIO:
            return False
    return True
