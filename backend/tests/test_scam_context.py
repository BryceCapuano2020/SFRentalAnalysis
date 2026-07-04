"""ScamContext assembly (persist.build_scam_context): the corpus dup/repost
queries fire for pass AND ambiguous rows (rule-reject never persists and stays
cheap), and a farm-shaped PASS demotes to ambiguous ('dup_corroborated')."""
from types import SimpleNamespace

from sfrentals import persist
from sfrentals.models import ParsedListing
from sfrentals.scam import rules


_BODY = ("furnished flat near the park with hardwood floors laundry and parking "
         "available now bright quiet top floor unit fresh paint dishwasher and "
         "great natural light throughout the whole apartment")


def mk(post_id=1, price=1600, beds=2, sqft=None, body=_BODY, image_count=0):
    return ParsedListing(cl_post_id=post_id, subarea="sfc", url="u", title="t",
                         body=body, price=price, beds=beds, sqft=sqft,
                         image_count=image_count)


class FakeConn:
    """Records every execute() and returns a canned result per call (in order),
    falling back to empty once exhausted."""

    def __init__(self, results=None):
        self.queries = []
        self._results = list(results or [])

    def execute(self, sql, params=None):
        self.queries.append(sql)
        rows = self._results.pop(0) if self._results else []
        return SimpleNamespace(fetchall=lambda: rows, fetchone=lambda: None)


def test_ambiguous_row_runs_dup_and_repost_queries():
    conn = FakeConn()
    ctx = persist.build_scam_context(
        conn, mk(sqft=1000), rules.Comp(4000, is_citywide=True),
        rules.RuleResult("ambiguous", "below_market_citywide"),
        signature="9q8yy:123", image_hashes=[11, 22])
    assert ctx.reason_code == "below_market_citywide"
    assert ctx.price_per_sqft == 1.6                 # 1600 / 1000
    assert ctx.body_dup == {"n_matches": 0, "n_distinct_hoods": 0, "price_spread": 0}
    assert ctx.image_dup == {"n_matches": 0, "n_distinct_hoods": 0}
    assert ctx.repost_group_size == 0
    # Three corpus lookups ran: body-dup, image-dup, repost-group.
    assert len(conn.queries) == 3


def test_reject_row_skips_all_corpus_queries():
    conn = FakeConn()
    ctx = persist.build_scam_context(
        conn, mk(), None, rules.RuleResult("reject", "room_not_apartment"),
        signature="9q8yy:123", image_hashes=[11, 22])
    assert ctx.rule.decision == "reject"
    assert conn.queries == []          # rule-reject never persists — stays cheap
    assert ctx.body_dup == {} and ctx.image_dup == {}
    assert ctx.repost_group_size == 0


def test_pass_row_without_dup_evidence_runs_queries_but_stays_pass():
    conn = FakeConn()
    ctx = persist.build_scam_context(
        conn, mk(), None, rules.RuleResult("pass", "clean"),
        signature="9q8yy:123", image_hashes=[11, 22])
    assert ctx.rule.decision == "pass" and ctx.reason_code == "clean"
    assert len(conn.queries) == 3       # PASS now pays the same corpus cost
    assert ctx.body_dup == {"n_matches": 0, "n_distinct_hoods": 0, "price_spread": 0}
    assert ctx.image_dup == {"n_matches": 0, "n_distinct_hoods": 0}
    assert ctx.repost_group_size == 0


def test_farm_shaped_pass_demotes_to_ambiguous_dup_corroborated():
    # body-dup matches span 2 neighborhoods -> farm-shaped -> demoted.
    # body_dup_signal hamming-filters in Python against the real simhash, so
    # the fake candidate rows must carry the listing's own simhash to match.
    from sfrentals.scam import fingerprint
    sh = fingerprint.simhash64(_BODY)
    conn = FakeConn(results=[[(sh, 100, 1600), (sh, 200, 1600)]])
    ctx = persist.build_scam_context(
        conn, mk(), None, rules.RuleResult("pass", "clean"),
        signature=None, image_hashes=[])
    assert ctx.rule.decision == "ambiguous"
    assert ctx.reason_code == "dup_corroborated"
    assert ctx.body_dup["n_distinct_hoods"] == 2


def test_pass_row_photos_with_missing_hashes_demotes_to_image_hash_missing():
    # scam_farm_b's live shape: image_count=5, but every image fetch silently
    # failed -- the image-dup signal was blind for this row (nothing to hash
    # against), so a rule-PASS can't trust "has photos" as corroboration.
    conn = FakeConn()
    ctx = persist.build_scam_context(
        conn, mk(image_count=5), None, rules.RuleResult("pass", "clean"),
        signature=None, image_hashes=[])
    assert ctx.rule.decision == "ambiguous"
    assert ctx.reason_code == "image_hash_missing"


def test_pass_row_zero_image_count_is_not_demoted():
    # image_count == 0 is a different, already-handled path (no photos
    # claimed at all) -- must never trip the missing-hash demotion.
    conn = FakeConn()
    ctx = persist.build_scam_context(
        conn, mk(image_count=0), None, rules.RuleResult("pass", "clean"),
        signature=None, image_hashes=[])
    assert ctx.rule.decision == "pass" and ctx.reason_code == "clean"


def test_pass_row_with_captured_hashes_is_not_demoted():
    conn = FakeConn()
    ctx = persist.build_scam_context(
        conn, mk(image_count=5), None, rules.RuleResult("pass", "clean"),
        signature=None, image_hashes=[11, 22])
    assert ctx.rule.decision == "pass" and ctx.reason_code == "clean"


def test_legit_relist_pass_stays_pass():
    # Same body, ONE hood, ONE price -- a relisted unit, not a farm.
    from sfrentals.scam import fingerprint
    sh = fingerprint.simhash64(_BODY)
    conn = FakeConn(results=[[(sh, 100, 1600)]])
    ctx = persist.build_scam_context(
        conn, mk(), None, rules.RuleResult("pass", "clean"),
        signature=None, image_hashes=[])
    assert ctx.rule.decision == "pass" and ctx.reason_code == "clean"
