"""Search-index stage (DESIGN §4 step 1-2).

Craigslist migrated its search results to a JSON API (sapi.craigslist.org);
the legacy HTML gallery is gone. We decode that API's compact array format to
recover post ids + detail URLs. Detail pages remain server-rendered HTML and
are parsed with selectolax (see detail.py) — deviation from DESIGN's
"selectolax over the HTML index" noted in the commit message.

Item array layout (observed): [postid_offset, _, _, price, geo, code, ...tagged]
where geo = "<locIdx>:..~<lat>~<lng>" and a tagged sublist [6, slug] holds the
URL slug. Real post id = decode.minPostingId + postid_offset.
"""
from __future__ import annotations

from typing import Iterable

import structlog

from ..config import settings
from ..models import IndexItem
from .client import PoliteClient

log = structlog.get_logger(__name__)

SAPI_URL = "https://sapi.craigslist.org/web/v8/postings/search/full"


def _tagged(item: list, tag: int):
    """Return the payload of the first [tag, ...] sublist in an item, else None."""
    for el in item:
        if isinstance(el, list) and el and el[0] == tag:
            return el[1:]
    return None


def decode(payload: dict, hostname: str = settings.hostname,
           only_subarea: str | None = settings.subarea) -> list[IndexItem]:
    """Decode a sapi search response into IndexItems, optionally subarea-filtered."""
    data = payload["data"]
    dec = data.get("decode")
    if not isinstance(dec, dict):  # terminal/empty page carries decode == 0
        return []
    min_id = dec["minPostingId"]
    locations = dec["locations"]

    out: list[IndexItem] = []
    for item in data.get("items", []):
        try:
            geo = item[4]
            loc_idx = int(geo.split("~")[0].split(":")[0])
            loc = locations[loc_idx]
            subarea = loc[2] if isinstance(loc, list) and len(loc) > 2 else None
            if only_subarea and subarea != only_subarea:
                continue
            slug_payload = _tagged(item, 6)
            slug = slug_payload[0] if slug_payload else "d"
            post_id = min_id + item[0]
            # item[3] = asking price; a sentinel <= 0 (observed -1) means no price.
            raw_price = item[3]
            price = (int(raw_price) if isinstance(raw_price, (int, float))
                     and raw_price > 0 else None)
            url = (
                f"https://{hostname}.craigslist.org/{subarea}/"
                f"{settings.category}/d/{slug}/{post_id}.html"
            )
            out.append(IndexItem(cl_post_id=post_id, subarea=subarea, url=url,
                                 price=price))
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            log.warning("index_decode_skip", err=str(exc))
    return out


def fetch(client: PoliteClient, cfg=settings, batch_size: int = 360,
          max_pages: int = 20) -> list[IndexItem]:
    """Fetch + decode index pages for the configured subarea/category.

    Paginates the sapi 'batch' cursor, stopping when the response's own
    ``totalResultCount`` is exhausted (primary signal) or a short/empty page /
    ``max_pages`` cap is hit. Safety net: a 400 on page N>0 (Craigslist's reply
    to over-pagination) ends the walk gracefully; a 400/403 on page 0 is a real
    failure and propagates.
    """
    items: list[IndexItem] = []
    seen = total = 0
    page = 0
    while page < max_pages:
        # batch = area-offset-size-PAGE-0; the 4th field is the page cursor.
        params = {
            "batch": f"{cfg.area_id}-0-{batch_size}-{page}-0",
            "cc": "US",
            "lang": "en",
            "searchPath": cfg.category,
            "sb": f"/{cfg.subarea}",
        }
        resp = client.get(SAPI_URL, **params)
        if resp.status_code == 400 and page > 0:
            log.warning("index_page_400", page=page, seen=seen)
            break
        resp.raise_for_status()
        payload = resp.json()
        data = payload["data"]
        page_items = data.get("items", [])
        if not page_items:
            break
        items.extend(decode(payload, cfg.hostname, cfg.subarea))
        seen += len(page_items)
        total = total or data.get("totalResultCount") or 0
        page += 1
        if (total and seen >= total) or len(page_items) < batch_size:
            break
    log.info("index_fetched", pages=page, items=len(items))
    return items


def dedupe(items: Iterable[IndexItem]) -> list[IndexItem]:
    """Collapse duplicate post ids (a post can appear across pages)."""
    seen: dict[int, IndexItem] = {}
    for it in items:
        seen.setdefault(it.cl_post_id, it)
    return list(seen.values())
