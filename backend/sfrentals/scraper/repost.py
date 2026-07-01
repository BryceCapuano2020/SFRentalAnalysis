"""Repost signature = geohash(lat/lng) + simhash(title+body) (DESIGN §4).

Same physical unit relisted under a new post id shares a repost_group_id when
its geohash prefix matches and its simhash is within a small Hamming distance
of a recent (<=90d) delisted listing. Stdlib-only; no geo/hash deps.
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


def simhash(text: str, bits: int = 64) -> int:
    tokens = _TOKEN_RE.findall((text or "").lower())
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
