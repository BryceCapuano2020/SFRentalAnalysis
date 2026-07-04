import pytest

from sfrentals.models import IndexItem
from sfrentals.scraper import amenities, detail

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
    # Normalized amenity enums recovered from the plain typed-link attr rows
    # (dropped before this fix — no labl, no flag class).
    assert p.attrs["housing_type"] == "apartment"
    assert p.attrs["laundry"] == "on_site"
    assert p.attrs["parking"] == "off_street"


@pytest.mark.parametrize("key, phrase, expected", [
    # housing type
    ("housing_type", "apartment", "apartment"),
    ("housing_type", "condo", "condo"),
    ("housing_type", "house", "house"),
    ("housing_type", "townhouse", "townhouse"),   # not misread as 'house'
    ("housing_type", "duplex", "duplex"),
    ("housing_type", "loft", "loft"),
    ("housing_type", "flat", "flat"),
    ("housing_type", "cottage/cabin", "other"),
    ("housing_type", "in-law", "other"),
    ("housing_type", "assisted living", "other"),
    # laundry
    ("laundry", "w/d in unit", "in_unit"),
    ("laundry", "w/d hookups", "hookups"),
    ("laundry", "laundry in bldg", "on_site"),
    ("laundry", "laundry on site", "on_site"),
    ("laundry", "no laundry on site", "none"),    # not misread as 'on_site'
    # parking
    ("parking", "attached garage", "garage"),
    ("parking", "detached garage", "garage"),
    ("parking", "off-street parking", "off_street"),  # not misread as 'street'
    ("parking", "street parking", "street"),
    ("parking", "carport", "carport"),
    ("parking", "valet parking", "off_street"),
    ("parking", "no parking", "none"),
    # unmapped → None (key omitted by caller)
    ("housing_type", "spaceship", None),
    ("laundry", "", None),
])
def test_amenity_phrase_normalization(key, phrase, expected):
    assert amenities.normalize(key, phrase) == expected


@pytest.mark.parametrize("href, expected", [
    ("https://x/search/apa?housing_type=1", "housing_type"),
    ("https://x/search/apa?laundry=3", "laundry"),
    ("https://x/search/apa?parking=4", "parking"),
    ("https://x/search/apa?pets_cat=1", None),    # class-encoded elsewhere
    ("https://x/d/1.html", None),
    (None, None),
])
def test_field_for_href(href, expected):
    assert amenities.field_for_href(href) == expected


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
    assert p.image_urls == []
    assert "western union" in (p.body or "").lower()


def test_parse_extracts_imglist_urls():
    # imgList URLs are exposed for perceptual hashing; count derives from them.
    p = detail.parse(load("detail_full.html"), _item())
    assert p.image_count == len(p.image_urls) > 0
    assert all(u.startswith("https://images.craigslist.org/") for u in p.image_urls)
    assert all(u.endswith("_600x450.jpg") for u in p.image_urls)  # full-size, not thumbs


@pytest.mark.parametrize("status, html, expected", [
    (200, "<h2>This posting has been flagged for removal</h2>", "flagged"),
    (200, "<h2>This posting has expired</h2>", "expired"),
    (200, "<h2>This posting has been deleted by its author</h2>", "deleted"),
    (404, "<html>Not Found</html>", "gone_404"),
    (200, "<title>Bright 1BR</title>", "unknown"),   # live page → parseable
    # 404 wins even if the body still carries a removal banner.
    (404, "This posting has expired", "gone_404"),
])
def test_classify_removal(status, html, expected):
    assert detail.classify_removal(status, html) == expected


def test_parse_strips_bold_markup_from_title():
    # Craigslist **bold** must not render literal asterisks in our UI.
    html = '<html><body><h1 id="titletextonly">**VIEWS**..VIEWS**</h1></body></html>'
    assert detail.parse(html, _item()).title == "VIEWS..VIEWS"


def test_missing_title_raises():
    with pytest.raises(ValueError):
        detail.parse("<html><body>nope</body></html>", _item())


def test_classify_removal_on_live_page():
    # A real listing page carries no removal marker → treated as parseable.
    assert detail.classify_removal(200, load("detail_full.html")) == detail.UNKNOWN
