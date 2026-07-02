"""Feed endpoint tests (/feeds/listings.rss, /feeds/listings.json): well-formed
XML that parses back, escaping of &/</quotes, filters honored, the 7-day
active-only window, the 50-item cap, JSON Feed 1.1 shape, and content-types.
Runs against the compose `db` (auto-skipped if down); reuses test_api helpers."""
from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from fastapi.testclient import TestClient

from sfrentals.api.app import app
from .test_api import hoods, ins

pytestmark = pytest.mark.db

client = TestClient(app)
ATOM = "{http://www.w3.org/2005/Atom}"


def _items(xml: str) -> list[ET.Element]:
    return ET.fromstring(xml).find("channel").findall("item")


# --- RSS -------------------------------------------------------------------

def test_rss_well_formed_and_content_type(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=3000, beds=1, seen=1)
    db.commit()
    r = client.get("/feeds/listings.rss")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/rss+xml")
    root = ET.fromstring(r.text)            # parses back → well-formed
    assert root.tag == "rss" and root.get("version") == "2.0"
    ch = root.find("channel")
    # channel self-link (atom) + descriptive title.
    self_link = ch.find(f"{ATOM}link")
    assert self_link.get("rel") == "self"
    assert "New SF rentals" in ch.find("title").text


def test_rss_item_shape(db):
    h = hoods(db)[0]
    ins(db, 42, h, price=3000, beds=1, seen=1)
    db.commit()
    hood_name = client.get("/api/meta/neighborhoods").json()
    name = next(n["name"] for n in hood_name if n["id"] == h)
    it = _items(client.get("/feeds/listings.rss").text)[0]
    assert it.find("title").text == f"$3,000 — Listing 42 ({name})"
    assert it.find("link").text == "https://cl/42"
    assert it.find("guid").text == "42"
    assert it.find("guid").get("isPermaLink") == "false"
    assert it.find("pubDate").text                       # RFC-822 pubDate present


def test_rss_escapes_special_chars(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=2500, beds=1, seen=1)
    # inject a title with XML-hostile characters.
    db.execute("UPDATE listings SET title = %s WHERE cl_post_id = 1",
               ('A & B <loft> "quote\'',))
    db.commit()
    raw = client.get("/feeds/listings.rss").text
    assert "&amp;" in raw and "&lt;loft&gt;" in raw     # escaped in the wire text
    title = _items(raw)[0].find("title").text            # decodes losslessly
    assert 'A & B <loft> "quote\'' in title


def test_rss_seven_day_window_and_active_only(db):
    h = hoods(db)[0]
    ins(db, 1, h, seen=1)                                # in window
    ins(db, 2, h, seen=8)                                # older than 7d → excluded
    ins(db, 3, h, seen=2, delisted=1)                    # delisted → excluded
    db.commit()
    guids = {it.find("guid").text for it in _items(client.get("/feeds/listings.rss").text)}
    assert guids == {"1"}


def test_rss_caps_at_50_newest_first(db):
    h = hoods(db)[0]
    for i in range(60):                                  # 60 within window
        ins(db, 100 + i, h, seen=i / 24.0 + 0.01)        # increasing age
    db.commit()
    items = _items(client.get("/feeds/listings.rss").text)
    assert len(items) == 50                              # cap
    assert items[0].find("guid").text == "100"           # newest first


def test_rss_filters_honored(db):
    h = hoods(db)
    ins(db, 1, h[0], price=2000, beds=1, seen=1)
    ins(db, 2, h[0], price=6000, beds=2, seen=1)
    ins(db, 3, h[1], price=2000, beds=1, seen=1)
    db.commit()
    g = lambda p: {it.find("guid").text
                   for it in _items(client.get("/feeds/listings.rss", params=p).text)}
    assert g({"hood": h[1]}) == {"3"}
    assert g({"beds": 2}) == {"2"}
    assert g({"max_price": 3000}) == {"1", "3"}


def test_rss_has_concession_filter(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=2000, beds=1, seen=1)
    ins(db, 2, h, price=2000, beds=1, seen=1)
    db.execute("UPDATE listings SET concessions = %s WHERE cl_post_id = 2",
               (["month_free"],))
    db.commit()
    g = {it.find("guid").text for it in
         _items(client.get("/feeds/listings.rss", params={"has_concession": "true"}).text)}
    assert g == {"2"}


# --- JSON Feed -------------------------------------------------------------

def test_json_feed_shape_and_content_type(db):
    h = hoods(db)[0]
    ins(db, 7, h, price=3000, beds=1, seen=1)
    db.commit()
    r = client.get("/feeds/listings.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/feed+json")
    feed = r.json()
    assert feed["version"] == "https://jsonfeed.org/version/1.1"
    assert feed["title"].startswith("New SF rentals")
    assert feed["feed_url"].endswith("/feeds/listings.json")
    item = feed["items"][0]
    assert item["id"] == "7"
    assert item["url"] == "https://cl/7"
    assert item["title"].startswith("$3,000 — ")
    assert item["date_published"]                        # ISO-8601 timestamp


def test_json_feed_respects_filters_and_window(db):
    h = hoods(db)[0]
    ins(db, 1, h, price=2000, beds=1, seen=1)
    ins(db, 2, h, price=9000, beds=1, seen=1)
    ins(db, 3, h, price=2000, beds=1, seen=9)            # outside window
    db.commit()
    ids = {i["id"] for i in
           client.get("/feeds/listings.json", params={"max_price": 3000}).json()["items"]}
    assert ids == {"1"}
