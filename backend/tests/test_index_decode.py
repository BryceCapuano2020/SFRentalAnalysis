import json

from sfrentals.scraper import index

from .conftest import load


def _payload():
    return json.loads(load("search_sapi.json"))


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
