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
