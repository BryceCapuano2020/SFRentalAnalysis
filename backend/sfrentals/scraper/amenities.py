"""Normalize Craigslist amenity phrasings into stable enum values.

CL exposes housing type / laundry / parking in the detail attrgroup as plain
``<div class="attr"><span class="valu"><a href="...?laundry=3">laundry on site
</a>`` rows: no ``span.labl`` and no flag class, so the base attr parser drops
them (unlike ``pets_cat`` etc., which carry a class). The category is encoded
only in the link's search-param (``housing_type=`` / ``laundry=`` / ``parking=``);
the visible text is the human phrase. This module recovers the field from the
href and maps the phrase to a stable enum deterministically. Unmapped phrases
return None so the caller omits the key.
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse

# Ordered (substring, enum) rules; first match wins. Order matters where one
# phrase contains another: "townhouse" before "house", "off-street" before
# "street", "no laundry"/"no parking" before their positive forms.
_HOUSING_RULES: list[tuple[str, str]] = [
    ("apartment", "apartment"),
    ("condo", "condo"),
    ("townhouse", "townhouse"),
    ("townhome", "townhouse"),
    ("duplex", "duplex"),
    ("loft", "loft"),
    ("flat", "flat"),
    ("house", "house"),
    ("cottage", "other"),
    ("cabin", "other"),
    ("in-law", "other"),
    ("manufactured", "other"),
    ("assisted living", "other"),
    ("land", "other"),
]

_LAUNDRY_RULES: list[tuple[str, str]] = [
    ("no laundry", "none"),
    ("in unit", "in_unit"),
    ("hookup", "hookups"),
    ("in bldg", "on_site"),
    ("on site", "on_site"),
]

_PARKING_RULES: list[tuple[str, str]] = [
    ("no parking", "none"),
    ("carport", "carport"),
    ("garage", "garage"),          # attached / detached garage
    ("off-street", "off_street"),
    ("valet", "off_street"),       # valet ~= managed off-street
    ("street parking", "street"),
]

# CL search-param name -> (attr key we store, phrase rule table).
_FIELDS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "housing_type": ("housing_type", _HOUSING_RULES),
    "laundry": ("laundry", _LAUNDRY_RULES),
    "parking": ("parking", _PARKING_RULES),
}

# Parking enums that count as "has parking" (non-street/none) for the filter.
PARKING_HAS = ("garage", "off_street", "carport")


def field_for_href(href: str | None) -> str | None:
    """Return the amenity attr key a CL search href encodes, or None."""
    if not href:
        return None
    try:
        qs = parse_qs(urlparse(href).query)
    except ValueError:
        return None
    for param, (key, _) in _FIELDS.items():
        if param in qs:
            return key
    return None


def normalize(key: str, text: str | None) -> str | None:
    """Map a raw CL phrase to the stable enum for ``key``; None if unmapped."""
    rules = next((r for k, r in _FIELDS.values() if k == key), None)
    if rules is None or not text:
        return None
    low = " ".join(text.lower().split())
    for needle, value in rules:
        if needle in low:
            return value
    return None
