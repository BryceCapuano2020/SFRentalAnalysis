"""Detail-page parse stage (DESIGN §4 step 4). selectolax over server-rendered
Craigslist listing HTML."""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Literal

import structlog
from selectolax.parser import HTMLParser

from .. import concessions
from ..models import IndexItem, ParsedListing
from . import amenities

log = structlog.get_logger(__name__)

_BEDS_RE = re.compile(r"(\d+)\s*br", re.I)
_BATHS_RE = re.compile(r"([\d.]+)\s*ba", re.I)
_SQFT_RE = re.compile(r"([\d,]+)\s*ft", re.I)
_IMGLIST_RE = re.compile(r"var imgList = (\[.*?\]);", re.S)
_INT_RE = re.compile(r"[^\d]")

# Craigslist removal verdicts. 'flagged' = community-flagged (our scam ground
# truth); the rest are innocent lifecycle outcomes. 'unknown' = a live/unremoved
# page (no marker, non-404).
RemovalReason = Literal["flagged", "expired", "deleted", "gone_404", "unknown"]
FLAGGED: RemovalReason = "flagged"
EXPIRED: RemovalReason = "expired"
DELETED: RemovalReason = "deleted"
GONE_404: RemovalReason = "gone_404"
UNKNOWN: RemovalReason = "unknown"

# Ordered so the most specific verdict wins if pages ever overlap.
_REMOVAL_MARKERS: tuple[tuple[str, RemovalReason], ...] = (
    ("This posting has been flagged for removal", FLAGGED),
    ("This posting has expired", EXPIRED),
    ("This posting has been deleted", DELETED),
)


def classify_removal(status_code: int, html: str) -> RemovalReason:
    """Map a detail response to Craigslist's removal verdict. UNKNOWN means the
    page is live (or an unrecognized removal) — treat it as a parseable listing."""
    if status_code == 404:
        return GONE_404
    for marker, reason in _REMOVAL_MARKERS:
        if marker in html:
            return reason
    return UNKNOWN


def _clean_int(text: str | None) -> int | None:
    if not text:
        return None
    digits = _INT_RE.sub("", text)
    return int(digits) if digits else None


def _text(tree: HTMLParser, selector: str) -> str | None:
    node = tree.css_first(selector)
    return node.text(strip=True) if node else None


def _parse_beds_baths_sqft(tree: HTMLParser) -> tuple[int | None, float | None, int | None]:
    beds = baths = sqft = None
    for node in tree.css("span.attr.important"):
        t = node.text(strip=True)
        low = t.lower()
        if "studio" in low and beds is None:
            beds = 0
        if (m := _BEDS_RE.search(t)) and beds is None:
            beds = int(m.group(1))
        if (m := _BATHS_RE.search(t)) and baths is None:
            baths = float(m.group(1))
        if (m := _SQFT_RE.search(t)) and sqft is None:
            sqft = _clean_int(m.group(1))
    # Fallback to the title 'housing' span (e.g. "/ 1br - 600ft2 -").
    if beds is None or sqft is None:
        housing = _text(tree, "span.housing") or ""
        if beds is None:
            beds = 0 if "studio" in housing.lower() else (
                int(m.group(1)) if (m := _BEDS_RE.search(housing)) else None)
        if sqft is None and (m := _SQFT_RE.search(housing)):
            sqft = _clean_int(m.group(1))
    return beds, baths, sqft


def _parse_attrs(tree: HTMLParser) -> dict:
    """Collect structured attributes (laundry, parking, pets, ...) into a dict."""
    attrs: dict = {}
    for grp in tree.css("div.attrgroup"):
        # key/value rows: <span class="labl">k</span><span class="valu">v</span>
        for row in grp.css("div.attr"):
            labl = row.css_first("span.labl")
            valu = row.css_first("span.valu")
            if labl and valu:
                key = labl.text(strip=True).rstrip(":").strip()
                attrs[key] = valu.text(strip=True)
            # class-encoded flags e.g. <div class="attr pets_cat">
            for cls in (row.attributes.get("class") or "").split():
                if cls not in ("attr",):
                    attrs.setdefault(cls, valu.text(strip=True) if valu else True)
            # Plain typed links (housing type / laundry / parking) carry no label
            # or flag class; recover the field from the link's search-param and
            # normalize the phrase to a stable enum.
            if valu and (a := valu.css_first("a")):
                key = amenities.field_for_href(a.attributes.get("href"))
                if key and key not in attrs:
                    if (norm := amenities.normalize(key, valu.text(strip=True))):
                        attrs[key] = norm
    return attrs


def _parse_posted_at(tree: HTMLParser) -> datetime | None:
    node = tree.css_first("time.timeago[datetime]")
    if not node:
        return None
    try:
        return datetime.fromisoformat(node.attributes["datetime"])
    except (ValueError, KeyError, TypeError):
        return None


def _image_urls(html: str) -> list[str]:
    """Full-size image URLs from the imgList JSON array (empty on absence/parse
    error). image_count derives from this — one parse, not two regexes."""
    if (m := _IMGLIST_RE.search(html)):
        try:
            return [o["url"] for o in json.loads(m.group(1))
                    if isinstance(o, dict) and o.get("url")]
        except json.JSONDecodeError:
            pass
    return []


def parse(html: str, item: IndexItem) -> ParsedListing:
    """Parse detail HTML into a ParsedListing (raises on missing title)."""
    tree = HTMLParser(html)
    title = _text(tree, "#titletextonly")
    if not title:
        raise ValueError(f"no title in detail for {item.cl_post_id}")
    # Strip Craigslist markdown emphasis; the ** renders literally in our UI.
    title = title.replace("**", "")

    beds, baths, sqft = _parse_beds_baths_sqft(tree)

    # Neighborhood free-text: small tag after the title, e.g. "(central sunset)".
    hood_raw = None
    small = tree.css_first("span.postingtitletext small")
    if small:
        hood_raw = small.text(strip=True).strip("()").strip() or None

    lat = lng = None
    map_node = tree.css_first("#map")
    if map_node:
        try:
            lat = float(map_node.attributes["data-latitude"])
            lng = float(map_node.attributes["data-longitude"])
        except (KeyError, TypeError, ValueError):
            pass

    body_node = tree.css_first("#postingbody")
    body = None
    if body_node:
        # Drop the print/QR helper block before extracting text.
        for junk in body_node.css("div.print-information"):
            junk.decompose()
        body = body_node.text(strip=True) or None

    image_urls = _image_urls(html)

    return ParsedListing(
        cl_post_id=item.cl_post_id,
        subarea=item.subarea,
        url=item.url,
        title=title,
        body=body,
        price=_clean_int(_text(tree, "span.price")),
        beds=beds,
        baths=baths,
        sqft=sqft,
        hood_raw=hood_raw,
        lat=lat,
        lng=lng,
        image_count=len(image_urls),
        image_urls=image_urls,
        attrs=_parse_attrs(tree),
        posted_at=_parse_posted_at(tree),
        concessions=concessions.detect(title, body),
    )
