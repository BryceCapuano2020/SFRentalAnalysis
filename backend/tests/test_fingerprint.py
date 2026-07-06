"""Content-fingerprint signals: simhash, dhash, dup-signal queries, capture cap.

Unit tests are pure; the dup-signal tests are DB-marked (need compose `db`)."""
import io

import pytest
from PIL import Image

from sfrentals import persist
from sfrentals.models import ParsedListing
from sfrentals.scam import fingerprint, rules
from sfrentals.scam.context import ScamContext
from sfrentals.scraper import pipeline, repost


# --- simhash ---------------------------------------------------------------

# A realistic template-length body: a one-word edit over a long token set moves
# only a couple of simhash bits (the intended near-dup behavior).
_BODY = (
    "bright and sunny top floor apartment featuring beautiful hardwood floors "
    "throughout a fully updated kitchen with brand new stainless steel appliances "
    "including dishwasher and microwave the spacious living room gets wonderful "
    "afternoon light and opens onto a private balcony with neighborhood views the "
    "bedroom easily fits a king bed and has a large closet the bathroom was "
    "recently remodeled with modern fixtures and tile in unit laundry is included "
    "along with one dedicated off street parking space the building is well "
    "maintained secure and located on a quiet tree lined street just minutes from "
    "transit shops restaurants cafes and parks available for immediate move in "
    "sorry no pets and no smoking please contact us today to schedule a showing")


def test_simhash_stable_and_signed():
    sh = fingerprint.simhash64(_BODY)
    assert sh == fingerprint.simhash64(_BODY)          # deterministic
    assert -(2 ** 63) <= sh < 2 ** 63                  # fits signed bigint


def test_simhash_near_dup_small_edit():
    a = fingerprint.simhash64(_BODY)
    b = fingerprint.simhash64(_BODY.replace("quiet tree", "leafy tree"))
    assert fingerprint.hamming(a, b) <= fingerprint.BODY_HAMMING_THRESHOLD


def test_simhash_far_for_different_text():
    a = fingerprint.simhash64(_BODY)
    b = fingerprint.simhash64(
        "spacious garden level studio with tile floors shared laundry no parking "
        "on a busy corridor close to freeway entrance pets welcome move in today")
    assert fingerprint.hamming(a, b) > 10


def test_simhash_none_when_too_short():
    assert fingerprint.simhash64("only a handful of words here") is None
    assert fingerprint.simhash64("") is None
    assert fingerprint.simhash64(None) is None


# --- shared core (repost.simhash_core) --------------------------------------
# repost.simhash (unsigned) and fingerprint.simhash64 (signed) both delegate to
# repost.simhash_core; these pin exact pre-refactor outputs and the
# signed/unsigned relationship so the two can't silently diverge again.

def test_repost_simhash_pinned_values():
    assert repost.simhash("hello world") == 13723176454590477
    assert repost.simhash("") == 0
    # >=MIN_TOKENS alpha-only tokens: fingerprint sees the identical token set.
    long_body = " ".join(
        ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
         "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
         "seventeen", "eighteen", "nineteen", "twenty", "twentyone"])
    assert repost.simhash(long_body) == 8606057436048500377
    assert fingerprint.simhash64(long_body) == 8606057436048500377


def test_repost_and_fingerprint_share_raw_value():
    """Both derive from the same repost.simhash_core output for identical
    (alpha-only) token sets -- only the sign convention differs."""
    unsigned = repost.simhash(_BODY)
    signed = fingerprint.simhash64(_BODY)
    assert signed == (unsigned - 2 ** 64 if unsigned >= 2 ** 63 else unsigned)
    assert fingerprint._to_unsigned(signed) == unsigned


def test_simhash_core_matches_public_wrappers():
    tokens = repost._TOKEN_RE.findall(_BODY.lower())
    raw = repost.simhash_core(tokens)
    assert raw == repost.simhash(_BODY)
    assert raw == fingerprint._to_unsigned(fingerprint.simhash64(_BODY))


# --- signed round-trip + bands --------------------------------------------

@pytest.mark.parametrize("u", [0, 1, 2 ** 63 - 1, 2 ** 63, 2 ** 64 - 1, 0xDEADBEEFCAFEBABE])
def test_signed_bigint_round_trip(u):
    s = fingerprint._to_signed(u)
    assert -(2 ** 63) <= s < 2 ** 63
    assert fingerprint._to_unsigned(s) == u


def test_simhash_bands_reconstruct_value():
    s = fingerprint._to_signed(0x0123456789ABCDEF)
    bands = fingerprint.simhash_bands(s)
    assert bands == (0xCDEF, 0x89AB, 0x4567, 0x0123)
    assert sum(b << (16 * k) for k, b in enumerate(bands)) == fingerprint._to_unsigned(s)


# --- dhash -----------------------------------------------------------------

def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _hill(base=0) -> Image.Image:
    # Rises then falls across x → non-trivial horizontal (dhash) structure.
    img = Image.new("L", (16, 16))
    px = img.load()
    for y in range(16):
        for x in range(16):
            px[x, y] = min(255, base + (x if x < 8 else 15 - x) * 12)
    return img


def _stripes() -> Image.Image:
    img = Image.new("L", (16, 16))
    px = img.load()
    for y in range(16):
        for x in range(16):
            px[x, y] = 255 if (x // 2) % 2 else 0
    return img


def test_dhash_identical_images_equal():
    b = _png(_hill())
    assert fingerprint.dhash64(b) == fingerprint.dhash64(b)


def test_dhash_brightened_is_near():
    # A uniform brightness shift preserves adjacent-pixel ordering → equal/near.
    a = fingerprint.dhash64(_png(_hill(base=0)))
    b = fingerprint.dhash64(_png(_hill(base=40)))
    assert fingerprint.hamming(a, b) <= 3


def test_dhash_different_images_far():
    a = fingerprint.dhash64(_png(_hill()))
    b = fingerprint.dhash64(_png(_stripes()))
    assert fingerprint.hamming(a, b) > 10


def test_dhash_none_on_decode_failure():
    assert fingerprint.dhash64(b"not an image") is None


# --- capture budget (mock client, NO live HTTP) ---------------------------

class _Resp:
    def __init__(self, content): self.content = content


class _FakeClient:
    def __init__(self, content=None, raise_exc=False):
        self._content = content
        self._raise = raise_exc
        self.calls = 0

    def get(self, url):
        self.calls += 1
        if self._raise:
            raise RuntimeError("boom")
        return _Resp(self._content)


def test_capture_caps_at_images_per_listing():
    client = _FakeClient(_png(_hill()))
    urls = [f"u{i}" for i in range(5)]
    hashes, remaining = pipeline._capture_images(client, urls, 1, budget=60)
    assert client.calls == pipeline.settings.images_per_listing
    assert len(hashes) == pipeline.settings.images_per_listing
    assert remaining == 60 - pipeline.settings.images_per_listing


def test_capture_truncated_by_budget():
    client = _FakeClient(_png(_hill()))
    hashes, remaining = pipeline._capture_images(client, ["a", "b"], 1, budget=1)
    assert client.calls == 1 and remaining == 0  # budget, not images_per_listing


def test_capture_exhausted_budget_skips_download():
    client = _FakeClient(_png(_hill()))
    hashes, remaining = pipeline._capture_images(client, ["a", "b"], 1, budget=0)
    assert client.calls == 0 and hashes == [] and remaining == 0


def test_capture_fetch_failure_non_fatal_but_counts_attempt():
    client = _FakeClient(raise_exc=True)
    hashes, remaining = pipeline._capture_images(client, ["a", "b"], 1, budget=60)
    assert hashes == [] and remaining == 58  # attempts still consume budget


def test_capture_cycle_wide_cap():
    # Threading budget across many listings caps total downloads per cycle.
    client = _FakeClient(_png(_hill()))
    budget = pipeline.settings.image_fetch_budget
    for i in range(40):  # 40 listings x 2 imgs = 80 wanted > 60 cap
        _, budget = pipeline._capture_images(client, ["a", "b"], i, budget)
    assert client.calls == pipeline.settings.image_fetch_budget and budget == 0


# --- dup-signal queries (DB) ----------------------------------------------

def _ins(conn, pid, *, simhash=None, hashes=(), hood=None, price=3000,
        delisted=False, signature=None):
    conn.execute(
        "INSERT INTO listings (cl_post_id, subarea, title, url, price, "
        "neighborhood_id, body_simhash, image_hashes, signature, delisted_at) VALUES "
        "(%s,'sfc','t',%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() END)",
        (pid, f"u/{pid}", price, hood, simhash, list(hashes), signature, delisted),
    )


@pytest.mark.db
def test_sql_bands_match_python_for_negative_hash(db):
    # Validates sign-safety: sh_band* generated columns == simhash_bands() even
    # for a negative (high-bit-set) simhash.
    sh = fingerprint._to_signed(0xF0E1D2C3B4A59687)
    _ins(db, 1, simhash=sh)
    row = db.execute(
        "SELECT sh_band0, sh_band1, sh_band2, sh_band3 FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert tuple(row) == fingerprint.simhash_bands(sh)


@pytest.mark.db
def test_body_dup_signal(db):
    hoods = [r[0] for r in db.execute("SELECT id FROM neighborhoods LIMIT 2")]
    base = fingerprint._to_signed(0x0123456789ABCDEF)
    near1 = fingerprint._to_signed(0x0123456789ABCDEF ^ 0b1)      # hamming 1
    near2 = fingerprint._to_signed(0x0123456789ABCDEF ^ 0b110)    # hamming 2
    far = fingerprint._to_signed(0x0123456789ABCDEF ^ 0xFFFF)     # hamming 16
    _ins(db, 1, simhash=near1, hood=hoods[0], price=3000)
    _ins(db, 2, simhash=near2, hood=hoods[1], price=5000)
    _ins(db, 3, simhash=far, hood=hoods[0], price=9999)
    _ins(db, 4, simhash=near1, hood=hoods[0], price=4000, delisted=True)  # inactive
    sig = persist.body_dup_signal(db, base, exclude_post_id=99)
    assert sig == {"n_matches": 2, "n_distinct_hoods": 2, "price_spread": 2000}


@pytest.mark.db
def test_body_dup_signal_excludes_self_and_handles_none(db):
    sh = fingerprint._to_signed(0x0123456789ABCDEF)
    _ins(db, 1, simhash=sh, hood=None, price=3000)
    assert persist.body_dup_signal(db, sh, exclude_post_id=1)["n_matches"] == 0
    assert persist.body_dup_signal(db, None, exclude_post_id=1) == {
        "n_matches": 0, "n_distinct_hoods": 0, "price_spread": 0}


@pytest.mark.db
def test_image_dup_signal(db):
    hoods = [r[0] for r in db.execute("SELECT id FROM neighborhoods LIMIT 2")]
    h1, h2, h3, h9 = 111, 222, 333, 999
    _ins(db, 1, hashes=[h1], hood=hoods[0])
    _ins(db, 2, hashes=[h2, h3], hood=hoods[1])
    _ins(db, 3, hashes=[h9], hood=hoods[0])
    _ins(db, 4, hashes=[h1], hood=hoods[0], delisted=True)  # inactive
    sig = persist.image_dup_signal(db, [h1, h2], exclude_post_id=99)
    assert sig == {"n_matches": 2, "n_distinct_hoods": 2}
    assert persist.image_dup_signal(db, [], exclude_post_id=99) == {
        "n_matches": 0, "n_distinct_hoods": 0}


@pytest.mark.db
def test_repost_group_signal(db):
    from sfrentals.scraper import repost
    hoods = [r[0] for r in db.execute("SELECT id FROM neighborhoods LIMIT 2")]
    sig = repost.signature(37.75, -122.45, "Nice 1BR", "hardwood floors laundry")
    same_sig = repost.signature(37.75, -122.45, "Nice 1BR", "hardwood floors laundry!")
    far_sig = repost.signature(10.0, 10.0, "Unrelated", "totally different unit")
    _ins(db, 1, hood=hoods[0], price=2000, signature=same_sig)
    _ins(db, 2, hood=hoods[1], price=2500, signature=same_sig)
    _ins(db, 3, hood=hoods[0], price=9999, signature=far_sig)  # different geohash cell
    got = persist.repost_group_signal(db, sig)
    assert got == {"n_matches": 2, "n_distinct_hoods": 2, "price_spread": 500}
    assert persist.repost_group_size(db, sig) == 2
    assert persist.repost_group_signal(db, None) == {
        "n_matches": 0, "n_distinct_hoods": 0, "price_spread": 0}


# --- batch-local clustering (pure, no DB) -----------------------------------
# Same-cycle template-farm twins: neither is persisted yet when the DB-side
# corpus queries run, so cluster_batch/demote_batch_duplicates are the only
# thing that sees them together.

_BODY_EDIT = _BODY.replace("quiet tree", "leafy tree")  # hamming <= 3 (see near-dup test above)
_BODY_FAR = ("spacious garden level studio with tile floors shared laundry no "
            "parking on a busy corridor close to freeway entrance pets welcome "
            "move in today")


def test_cluster_batch_groups_near_dup_bodies():
    sh_a = fingerprint.simhash64(_BODY)
    sh_b = fingerprint.simhash64(_BODY_EDIT)
    sh_c = fingerprint.simhash64(_BODY_FAR)
    entries = [(1, sh_a, [], None), (2, sh_b, [], None), (3, sh_c, [], None)]
    clusters = fingerprint.cluster_batch(entries)
    assert len(clusters) == 1
    assert set(clusters[0]) == {1, 2}


def test_cluster_batch_groups_shared_image_dhash():
    # Bodies too short to simhash (None) -- only the shared dhash should link them.
    entries = [(1, None, [111, 222], None), (2, None, [222, 333], None), (3, None, [999], None)]
    clusters = fingerprint.cluster_batch(entries)
    assert len(clusters) == 1
    assert set(clusters[0]) == {1, 2}


def test_cluster_batch_groups_matching_repost_signature():
    sig_a = repost.signature(37.75, -122.45, "Nice 1BR", "hardwood floors laundry")
    sig_b = repost.signature(37.75, -122.45, "Nice 1BR", "hardwood floors laundry!")
    sig_far = repost.signature(10.0, 10.0, "Unrelated", "totally different unit")
    entries = [(1, None, [], sig_a), (2, None, [], sig_b), (3, None, [], sig_far)]
    clusters = fingerprint.cluster_batch(entries)
    assert len(clusters) == 1
    assert set(clusters[0]) == {1, 2}


def test_cluster_batch_no_signal_overlap_yields_no_clusters():
    sh_a = fingerprint.simhash64(_BODY)
    sh_c = fingerprint.simhash64(_BODY_FAR)
    entries = [(1, sh_a, [], None), (2, sh_c, [], None)]
    assert fingerprint.cluster_batch(entries) == []


# --- demote_batch_duplicates: farm-shape composes with DB-side demotion ----

def _listing(pid, price=2000, body=_BODY):
    return ParsedListing(cl_post_id=pid, subarea="sfc", url=f"u{pid}", title="t",
                         body=body, price=price, beds=1, image_count=1)


def _pass_ctx(listing):
    return ScamContext(listing, None, rules.RuleResult("pass", "clean"))


def test_demote_batch_duplicates_spans_two_hoods_demotes_pass_rows():
    p1, p2 = _listing(1), _listing(2, body=_BODY_EDIT)
    ctx1, ctx2 = _pass_ctx(p1), _pass_ctx(p2)
    fingerprint.demote_batch_duplicates(
        [p1, p2], [ctx1, ctx2], hoods={1: 10, 2: 20}, sigs={1: None, 2: None},
        img_hashes={1: [], 2: []})
    for ctx in (ctx1, ctx2):
        assert ctx.rule.decision == "ambiguous"
        assert ctx.rule.reason_code == "batch_dup"
        assert ctx.batch_dup == {"n_matches": 1, "n_distinct_hoods": 2, "price_spread": 0}


def test_demote_batch_duplicates_same_hood_same_price_stays_pass():
    p1, p2 = _listing(1), _listing(2, body=_BODY_EDIT)
    ctx1, ctx2 = _pass_ctx(p1), _pass_ctx(p2)
    fingerprint.demote_batch_duplicates(
        [p1, p2], [ctx1, ctx2], hoods={1: 10, 2: 10}, sigs={1: None, 2: None},
        img_hashes={1: [], 2: []})
    for ctx in (ctx1, ctx2):
        assert ctx.rule.decision == "pass"
        assert ctx.batch_dup == {}


def test_demote_batch_duplicates_price_spread_over_threshold_demotes():
    p1 = _listing(1, price=2000)
    p2 = _listing(2, price=2000 + rules.FARM_PRICE_SPREAD + 1, body=_BODY_EDIT)
    ctx1, ctx2 = _pass_ctx(p1), _pass_ctx(p2)
    fingerprint.demote_batch_duplicates(
        [p1, p2], [ctx1, ctx2], hoods={1: 10, 2: 10}, sigs={1: None, 2: None},
        img_hashes={1: [], 2: []})
    assert ctx1.rule.reason_code == "batch_dup" and ctx2.rule.reason_code == "batch_dup"


def test_demote_batch_duplicates_skips_rows_not_still_pass():
    # A rule-reject row and an already DB-demoted ambiguous row must not be
    # touched -- batch demotion only ever acts on rows still 'pass'.
    p1, p2, p3 = _listing(1), _listing(2, body=_BODY_EDIT), _listing(3, body=_BODY_EDIT)
    ctx1 = ScamContext(p1, None, rules.RuleResult("reject", "implausible_price"))
    ctx2 = ScamContext(p2, None, rules.RuleResult("ambiguous", "dup_corroborated"))
    ctx3 = _pass_ctx(p3)
    fingerprint.demote_batch_duplicates(
        [p1, p2, p3], [ctx1, ctx2, ctx3],
        hoods={1: 10, 2: 20, 3: 30}, sigs={1: None, 2: None, 3: None},
        img_hashes={1: [], 2: [], 3: []})
    assert ctx1.rule.decision == "reject" and ctx1.batch_dup == {}
    assert ctx2.rule.decision == "ambiguous" and ctx2.rule.reason_code == "dup_corroborated"
    assert ctx2.batch_dup == {}  # left untouched, not clobbered
    assert ctx3.rule.decision == "ambiguous" and ctx3.rule.reason_code == "batch_dup"
