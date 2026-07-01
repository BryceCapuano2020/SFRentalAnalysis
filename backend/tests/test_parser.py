import pytest

from sfrentals.models import IndexItem
from sfrentals.scraper import detail

from .conftest import load


def _item(pid=7944580040, sub="sfc"):
    return IndexItem(pid, sub, f"https://sfbay.craigslist.org/{sub}/apa/d/x/{pid}.html")


def test_parse_full_listing():
    p = detail.parse(load("detail_full.html"), _item())
    assert p.title == "Bright Corner 1BR/1BA in Central Sunset"
    assert p.price == 1595
    assert p.beds == 1
    assert p.baths == 1.0
    assert p.sqft == 600
    assert p.lat == pytest.approx(37.754051)
    assert p.lng == pytest.approx(-122.480759)
    assert p.image_count > 0
    assert p.posted_at is not None and p.posted_at.year == 2026
    assert "cats are OK" in str(p.attrs).lower() or "pets_cat" in p.attrs


def test_parse_minimal_listing_missing_price_and_beds():
    # Real captured listing with no price and no bed/ft attrs.
    p = detail.parse(load("detail_minimal.html"), _item(7944584398))
    assert p.title
    assert p.price is None
    assert p.lat is not None and p.lng is not None


def test_parse_scam_fixture_fields():
    p = detail.parse(load("detail_scam.html"), _item(1234567890))
    assert p.beds == 2 and p.baths == 1.0 and p.sqft == 1100
    assert p.hood_raw == "soma / south beach"
    assert p.image_count == 0
    assert "western union" in (p.body or "").lower()


def test_missing_title_raises():
    with pytest.raises(ValueError):
        detail.parse("<html><body>nope</body></html>", _item())


def test_is_expired_detects_removed_post():
    assert detail.is_expired("... This posting has been deleted by its author. ...")
    assert not detail.is_expired(load("detail_full.html"))
