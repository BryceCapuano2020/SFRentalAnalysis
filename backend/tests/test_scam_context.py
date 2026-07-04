"""ScamContext assembly (persist.build_scam_context): the expensive corpus
dup/repost queries must fire ONLY for rule-ambiguous rows."""
from types import SimpleNamespace

from sfrentals import persist
from sfrentals.models import ParsedListing
from sfrentals.scam import rules


_BODY = ("furnished flat near the park with hardwood floors laundry and parking "
         "available now bright quiet top floor unit fresh paint dishwasher and "
         "great natural light throughout the whole apartment")


def mk(post_id=1, price=1600, beds=2, sqft=None, body=_BODY):
    return ParsedListing(cl_post_id=post_id, subarea="sfc", url="u", title="t",
                         body=body, price=price, beds=beds, sqft=sqft)


class FakeConn:
    """Records every execute() and returns an empty result set."""

    def __init__(self):
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append(sql)
        return SimpleNamespace(fetchall=lambda: [], fetchone=lambda: None)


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
    # Three corpus lookups ran: body-dup, image-dup, repost-size.
    assert len(conn.queries) == 3


def test_pass_and_reject_rows_skip_all_corpus_queries():
    for decision, reason in (("pass", "clean"), ("reject", "room_not_apartment")):
        conn = FakeConn()
        ctx = persist.build_scam_context(
            conn, mk(), None, rules.RuleResult(decision, reason),
            signature="9q8yy:123", image_hashes=[11, 22])
        assert ctx.rule.decision == decision
        assert conn.queries == []          # no dup-signal cost for decided rows
        assert ctx.body_dup == {} and ctx.image_dup == {}
        assert ctx.repost_group_size == 0
