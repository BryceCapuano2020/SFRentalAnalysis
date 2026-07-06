"""Move-in concession detection: deterministic regex over listing title+body.

Landlord concessions ("1 month free", "no deposit") are a soft-market signal
and a renter filter. Labels are high-precision — concession CONTEXT is required
so "free parking"/"smoke free building" never match. The canonical labels and
patterns mirror migrations/0003_concessions.sql (SQL uses `\\y` word boundaries
in place of `\\b`); parity is asserted in tests.
"""
from __future__ import annotations

import re

# Canonical labels, stable across SQL backfill and Python ingest.
LABELS = ("month_free", "no_deposit", "reduced_deposit", "move_in_special", "dollars_off")

# label → case-insensitive pattern. Word boundaries keep matches in concession
# context: "month free"/"free month|rent" (not "smoke free"/"free parking").
_PATTERNS: dict[str, str] = {
    "month_free": r"\bmonths?\s+free\b|\bfree\s+(?:month|rent)\b",
    "no_deposit": r"\bno\s+(?:security\s+)?deposit\b",
    "reduced_deposit": r"\b(?:reduced|half|low)\s+deposit\b|\bdeposit\s+special\b",
    "move_in_special": r"\bmove[-\s]?in\s+special\b",
    "dollars_off": r"\$\d[\d,]*\s+off\b",
}
_COMPILED = {label: re.compile(pat, re.I) for label, pat in _PATTERNS.items()}


def to_sql_pattern(pattern: str) -> str:
    """Mechanically translate a Python `_PATTERNS` regex to the Postgres ARE form
    used in migrations/0003_concessions.sql: `\\b` word boundaries become `\\y`
    and non-capturing groups `(?:...)` become plain groups `(...)` (Postgres
    ARE supports `(?:...)` too, but the migration was written with plain groups).
    Tests assert every SQL pattern equals `to_sql_pattern(_PATTERNS[label])`
    byte-for-byte, so the two can't silently drift apart."""
    return pattern.replace("(?:", "(").replace(r"\b", r"\y")


def detect(title: str | None, body: str | None) -> list[str]:
    """Return canonical concession labels found in title+body (sorted; [] = none)."""
    text = f"{title or ''} {body or ''}"
    return sorted(label for label, rx in _COMPILED.items() if rx.search(text))
