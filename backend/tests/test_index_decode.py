import copy
import json

import httpx
import pytest

from sfrentals.scraper import index

from .conftest import load


def _payload():
    return json.loads(load("search_sapi.json"))


# --- pagination (fetch) test scaffolding ---

_BASE = _payload()
_DECODE = _BASE["data"]["decode"]
_SFC_ITEM = next(it for it in _BASE["data"]["items"] if str(it[4]).startswith("5:"))


class _FakeResp:
    def __init__(self, payload=None, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("GET", index.SAPI_URL)
            httpx.Response(self.status_code, request=req).raise_for_status()


class _FakeClient:
    """Serves canned responses in order; over-fetching raises IndexError."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    def get(self, url, **params):
        self.calls += 1
        return self._responses.pop(0)


def _page(n_items, total, start=0):
    items = []
    for i in range(n_items):
        it = copy.deepcopy(_SFC_ITEM)
        it[0] = start + i  # unique post-id offset
        items.append(it)
    return _FakeResp({"data": {"decode": _DECODE, "items": items,
                               "totalResultCount": total}})


def test_decode_filters_to_sfc_and_builds_urls():
    items = index.decode(_payload(), hostname="sfbay", only_subarea="sfc")
    assert items, "expected sfc items in fixture"
    assert all(it.subarea == "sfc" for it in items)
    for it in items:
        assert it.url.startswith("https://sfbay.craigslist.org/sfc/apa/d/")
        assert it.url.endswith(f"/{it.cl_post_id}.html")
        assert it.cl_post_id > 7_000_000_000  # real id = minPostingId + offset


def test_decode_without_filter_includes_other_subareas():
    all_items = index.decode(_payload(), only_subarea=None)
    sfc_items = index.decode(_payload(), only_subarea="sfc")
    assert len(all_items) > len(sfc_items)


def test_dedupe_collapses_duplicate_ids():
    items = index.decode(_payload(), only_subarea="sfc")
    doubled = items + items
    assert len(index.dedupe(doubled)) == len(items)


def test_fetch_stops_at_total_result_count():
    """Terminates on the API's own count even when the last page is full-size.

    total == 2 * batch_size is the exact-multiple case that made the old
    short-page check walk one page past the end and trip a 400.
    """
    client = _FakeClient([_page(3, total=6, start=0), _page(3, total=6, start=3)])
    items = index.fetch(client, batch_size=3, max_pages=10)
    assert client.calls == 2  # no over-fetch past the reported total
    assert len(items) == 6


def test_fetch_400_after_first_page_ends_gracefully():
    """A 400 on page N>0 (over-pagination) stops the walk without raising."""
    client = _FakeClient([
        _page(3, total=999, start=0),   # total unreachable → keep paging
        _page(3, total=999, start=3),
        _FakeResp(status=400),          # Craigslist rejects the over-page
    ])
    items = index.fetch(client, batch_size=3, max_pages=10)
    assert client.calls == 3
    assert len(items) == 6  # both good pages retained


def test_fetch_page0_400_raises():
    """A 400 on page 0 is a real failure and propagates to the cycle."""
    client = _FakeClient([_FakeResp(status=400)])
    with pytest.raises(httpx.HTTPStatusError):
        index.fetch(client, batch_size=3, max_pages=10)
