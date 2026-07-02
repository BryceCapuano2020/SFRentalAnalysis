"""Renter-facing syndication feeds under /feeds (NOT /api): follow new listings
without an account. RSS 2.0 (application/rss+xml) + JSON Feed 1.1
(application/feed+json) over the same ACTIVE, last-7-days, newest-first,
capped-at-50 source (queries.feed_listings), with hood/beds/max_price/
has_concession filters. XML is built with stdlib ElementTree, which escapes
&, <, > and quotes in text and attributes."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from email.utils import format_datetime

import psycopg
from fastapi import APIRouter, Depends, Query, Request, Response

from .. import queries as q
from ..deps import get_conn

router = APIRouter()

ATOM = "http://www.w3.org/2005/Atom"
JSON_FEED_VERSION = "https://jsonfeed.org/version/1.1"


def _item_title(row: dict) -> str:
    """'$PRICE — title (hood)'; price/hood omitted when unknown."""
    price = f"${row['price']:,}" if row["price"] is not None else "$?"
    hood = f" ({row['neighborhood']})" if row["neighborhood"] else ""
    return f"{price} — {row['title']}{hood}"


def _feed_title(hood_name: str | None, beds: int | None,
                max_price: int | None, has_concession: bool | None) -> str:
    """Descriptive channel title reflecting the active filters."""
    parts: list[str] = []
    if beds is not None:
        parts.append("Studio" if beds == 0 else f"{beds}BR")
    if hood_name:
        parts.append(hood_name)
    if max_price is not None:
        parts.append(f"under ${max_price:,}")
    if has_concession:
        parts.append("with concessions")
    suffix = f" — {', '.join(parts)}" if parts else ""
    return f"New SF rentals{suffix}"


def _render_rss(rows: list[dict], *, title: str, self_url: str,
                home_url: str) -> str:
    ET.register_namespace("atom", ATOM)
    rss = ET.Element("rss", {"version": "2.0"})
    ch = ET.SubElement(rss, "channel")
    ET.SubElement(ch, "title").text = title
    ET.SubElement(ch, "link").text = home_url
    ET.SubElement(ch, "description").text = f"{title} — first seen in the last 7 days."
    ET.SubElement(ch, f"{{{ATOM}}}link",
                  {"href": self_url, "rel": "self", "type": "application/rss+xml"})
    for row in rows:
        it = ET.SubElement(ch, "item")
        ET.SubElement(it, "title").text = _item_title(row)
        ET.SubElement(it, "link").text = row["url"]
        ET.SubElement(it, "guid", {"isPermaLink": "false"}).text = str(row["cl_post_id"])
        ET.SubElement(it, "pubDate").text = format_datetime(row["first_seen"])
    body = ET.tostring(rss, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>{body}'


def _render_json(rows: list[dict], *, title: str, self_url: str,
                 home_url: str) -> dict:
    return {
        "version": JSON_FEED_VERSION,
        "title": title,
        "home_page_url": home_url,
        "feed_url": self_url,
        "items": [
            {"id": str(row["cl_post_id"]),
             "url": row["url"],
             "title": _item_title(row),
             "content_text": _item_title(row),
             "date_published": row["first_seen"].isoformat()}
            for row in rows
        ],
    }


def _load(request: Request, conn: psycopg.Connection, hood: int | None,
          beds: int | None, max_price: int | None,
          has_concession: bool | None) -> tuple[list[dict], str]:
    rows = q.feed_listings(conn, hood=hood, beds=beds, max_price=max_price,
                           has_concession=has_concession)
    hood_name = q.neighborhood_name(conn, hood) if hood is not None else None
    return rows, _feed_title(hood_name, beds, max_price, has_concession)


@router.get("/listings.rss")
def listings_rss(
    request: Request,
    hood: int | None = None,
    beds: int | None = None,
    max_price: int | None = Query(None, gt=0),
    has_concession: bool | None = None,
    conn: psycopg.Connection = Depends(get_conn),
):
    rows, title = _load(request, conn, hood, beds, max_price, has_concession)
    xml = _render_rss(rows, title=title, self_url=str(request.url),
                      home_url=str(request.base_url))
    return Response(content=xml, media_type="application/rss+xml")


@router.get("/listings.json")
def listings_json(
    request: Request,
    hood: int | None = None,
    beds: int | None = None,
    max_price: int | None = Query(None, gt=0),
    has_concession: bool | None = None,
    conn: psycopg.Connection = Depends(get_conn),
):
    rows, title = _load(request, conn, hood, beds, max_price, has_concession)
    feed = _render_json(rows, title=title, self_url=str(request.url),
                        home_url=str(request.base_url))
    return Response(content=json.dumps(feed), media_type="application/feed+json")
