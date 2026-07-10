"""DB-backed pipeline logic tests. Require the compose `db` service:
`docker compose up -d db` (auto-skipped if unreachable)."""
import dataclasses
import uuid
from collections import Counter
from types import SimpleNamespace

import psycopg
import pytest

from sfrentals import comps, persist, sweep
from sfrentals.api import queries
from sfrentals.config import settings
from sfrentals.geo import neighborhoods
from sfrentals.models import IndexItem, ParsedListing, Verdict
from sfrentals.scam import llm, rules
from sfrentals.scraper import detail, index, pipeline, repost
from sfrentals.scraper.client import BlockedError

pytestmark = pytest.mark.db


def mk(pid=1, price=3000, beds=1, lat=37.7749, lng=-122.4194, title="Sunny 1BR",
       body="hardwood floors quiet street") -> ParsedListing:
    return ParsedListing(cl_post_id=pid, subarea="sfc", url=f"u/{pid}", title=title,
                         body=body, price=price, beds=beds, baths=1.0, sqft=650,
                         lat=lat, lng=lng, image_count=4)


def _persist(conn, listing):
    hood = neighborhoods.resolve(conn, listing.lat, listing.lng)
    sig = repost.signature(listing.lat, listing.lng, listing.title, listing.body)
    group = persist.match_repost_group(conn, sig, listing.price, listing.beds)
    persist.upsert_listing(conn, listing, hood, sig, group)
    return sig


def test_neighborhood_resolve_and_geom(db):
    # SF City Hall coordinates resolve to a neighborhood.
    hood = neighborhoods.resolve(db, 37.7793, -122.4193)
    assert hood is not None
    _persist(db, mk())
    row = db.execute("SELECT neighborhood_id, geom IS NOT NULL FROM listings").fetchone()
    assert row[0] is not None and row[1] is True


def test_price_history_appended_only_on_change(db):
    _persist(db, mk(price=3000))
    _persist(db, mk(price=3000))  # unchanged
    _persist(db, mk(price=2800))  # price cut
    prices = [r[0] for r in db.execute(
        "SELECT price FROM price_history WHERE cl_post_id=1 ORDER BY observed_at")]
    assert prices == [3000, 2800]


def test_sweep_absent_delists_after_miss_limit(db):
    _persist(db, mk(pid=1))
    _persist(db, mk(pid=2))
    # id=1 present each cycle, id=2 absent.
    for _ in range(persist.settings.miss_limit):
        persist.sweep_absent(db, present_ids=[1])
    active = {r[0] for r in db.execute(
        "SELECT cl_post_id FROM listings WHERE delisted_at IS NULL")}
    assert active == {1}


def test_delist_expired(db):
    _persist(db, mk(pid=9))
    assert persist.delist(db, {9: "expired"}) == 1
    assert persist.delist(db, {9: "expired"}) == 0  # already delisted
    assert db.execute(
        "SELECT delist_reason FROM listings WHERE cl_post_id=9").fetchone()[0] == "expired"


def test_reappearance_undelists(db):
    _persist(db, mk(pid=5))
    persist.delist(db, {5: "expired"})
    persist.touch_seen(db, [(5, None)])
    row = db.execute("SELECT delisted_at, miss_count FROM listings WHERE cl_post_id=5").fetchone()
    assert row[0] is None and row[1] == 0


_UNIT_BODY = (
    "Charming 1BR near Dolores Park. Renovated kitchen with stainless steel "
    "appliances, sunny south-facing windows, refinished hardwood floors, in-unit "
    "laundry, walk-in closet, close to BART and the J-Church line. No pets.")


def test_repost_chaining_links_relisted_unit(db):
    original = mk(pid=100, price=3200, title="Charming 1BR near Dolores Park",
                  body=_UNIT_BODY)
    _persist(db, original)
    persist.delist(db, {100: "expired"})
    # Same unit relisted cheaper: same coords, lightly edited copy.
    relist = mk(pid=200, price=2950, title="Charming 1BR near Dolores Park",
                body=_UNIT_BODY + " Price reduced this week, schedule a tour today.")
    _persist(db, relist)
    groups = [r[0] for r in db.execute(
        "SELECT repost_group_id FROM listings WHERE cl_post_id IN (100,200) "
        "ORDER BY cl_post_id")]
    assert groups[0] is not None and groups[0] == groups[1]


def test_repost_links_concurrent_active_duplicates(db):
    # Same unit posted several times at once (all active, none delisted) — the
    # "1340 Taylor St listed 6x" case that delisted-only matching missed.
    for pid in (300, 301, 302):
        _persist(db, mk(pid=pid, price=21420, title="1340 Taylor St - 1370-010",
                        body=_UNIT_BODY))
    groups = {r[0] for r in db.execute(
        "SELECT repost_group_id FROM listings WHERE cl_post_id IN (300,301,302)")}
    assert len(groups) == 1 and None not in groups


def test_backfill_groups_existing_active_duplicates(db):
    # Pre-fix state: identical active listings that were never grouped.
    for pid in (400, 401, 402):
        _persist(db, mk(pid=pid, title="1340 Taylor St - 1370-010", body=_UNIT_BODY))
    db.execute("UPDATE listings SET repost_group_id = NULL")
    assert persist.backfill_repost_groups(db) == 3
    groups = {r[0] for r in db.execute(
        "SELECT repost_group_id FROM listings WHERE cl_post_id IN (400,401,402)")}
    assert len(groups) == 1 and None not in groups
    assert persist.backfill_repost_groups(db) == 0   # idempotent


def test_backfill_leaves_distinct_units_ungrouped(db):
    _persist(db, mk(pid=500, title="Charming 1BR near Dolores Park", body=_UNIT_BODY))
    _persist(db, mk(pid=501, title="Spacious 3BR house",
                    body="Large backyard, garage parking, updated bathrooms, "
                         "dishwasher, close to Ocean Beach, washer dryer included."))
    db.execute("UPDATE listings SET repost_group_id = NULL")
    assert persist.backfill_repost_groups(db) == 0
    assert all(r[0] is None for r in db.execute(
        "SELECT repost_group_id FROM listings WHERE cl_post_id IN (500,501)"))


def test_repost_does_not_link_different_unit(db):
    _persist(db, mk(pid=101, title="Charming 1BR near Dolores Park", body=_UNIT_BODY))
    persist.delist(db, {101: "expired"})
    # Different unit at the same geohash → no chaining.
    other = mk(pid=201, title="Spacious 3BR house",
               body="Large backyard, garage parking, updated bathrooms, dishwasher, "
                    "close to Ocean Beach and Golden Gate Park, washer dryer included.")
    _persist(db, other)
    g = db.execute("SELECT repost_group_id FROM listings WHERE cl_post_id=201").fetchone()[0]
    assert g is None


# Same coords + a shared templated body, the property-manager multi-unit case
# (DESIGN §4 false-merge fix): geohash+simhash alone would chain these.
_TEMPLATE_BODY = (
    "Welcome home! Newly renovated building with on-site laundry, secure "
    "entry, and a friendly management team. Steps from transit and shopping. "
    "Contact us today to schedule a tour.")


def test_repost_does_not_link_different_beds_same_template(db):
    _persist(db, mk(pid=600, beds=1, price=2800, title="Unit 4B", body=_TEMPLATE_BODY))
    persist.delist(db, {600: "expired"})
    # Different unit, same building, same PM template copy, different bed count.
    _persist(db, mk(pid=601, beds=3, price=3100, title="Unit 4B", body=_TEMPLATE_BODY))
    g = db.execute("SELECT repost_group_id FROM listings WHERE cl_post_id=601").fetchone()[0]
    assert g is None


def test_repost_does_not_link_implausible_price_gap_same_template(db):
    _persist(db, mk(pid=610, beds=1, price=2000, title="Unit 2A", body=_TEMPLATE_BODY))
    persist.delist(db, {610: "expired"})
    # Same beds, same template, but >2x price -- a different, much larger unit.
    _persist(db, mk(pid=611, beds=1, price=4600, title="Unit 2A", body=_TEMPLATE_BODY))
    g = db.execute("SELECT repost_group_id FROM listings WHERE cl_post_id=611").fetchone()[0]
    assert g is None


def test_repost_null_beds_does_not_bridge_different_beds_clusters(db):
    # Finding D2: plausible_relist() used to treat "beds unknown on one side"
    # as permissive, so a beds-unparsed relist of the SAME unit/copy could
    # bridge a 1BR's group and a 2BR's group into one repost_group_id even
    # though the two ends never match each other's beds. Same coords/body
    # throughout so matches() (geo+simhash) always passes -- beds is the only
    # variable under test.
    _persist(db, mk(pid=640, beds=1, price=2800, title="Unit 4B", body=_TEMPLATE_BODY))
    persist.delist(db, {640: "expired"})
    # Beds failed to parse on this relist -- must NOT join the 1BR's group.
    _persist(db, mk(pid=641, beds=None, price=2800, title="Unit 4B", body=_TEMPLATE_BODY))
    persist.delist(db, {641: "expired"})
    # A later 2BR relist of the same copy -- must NOT chain through 641 either.
    _persist(db, mk(pid=642, beds=2, price=2900, title="Unit 4B", body=_TEMPLATE_BODY))

    g = dict(db.execute(
        "SELECT cl_post_id, repost_group_id FROM listings "
        "WHERE cl_post_id IN (640,641,642)").fetchall())
    # None of the three ever join a group -- each pairwise beds check (1 vs
    # None, None vs 2, 1 vs 2) is a mismatch, so nothing bridges.
    assert g[640] is None and g[641] is None and g[642] is None


def test_repost_links_genuine_relist_same_beds_same_price(db):
    _persist(db, mk(pid=620, beds=1, price=3000, title="Charming 1BR near Dolores Park",
                    body=_UNIT_BODY))
    persist.delist(db, {620: "expired"})
    _persist(db, mk(pid=621, beds=1, price=3000, title="Charming 1BR near Dolores Park",
                    body=_UNIT_BODY + " Available now, come see it today."))
    g = [r[0] for r in db.execute(
        "SELECT repost_group_id FROM listings WHERE cl_post_id IN (620,621) "
        "ORDER BY cl_post_id")]
    assert g[0] is not None and g[0] == g[1]


def test_repost_links_genuine_relist_after_moderate_price_cut(db):
    # Same unit, same beds, relisted 12% cheaper -- a core price-cut-repost case
    # that must keep chaining even with the new distinctness guard.
    _persist(db, mk(pid=630, beds=2, price=4000, title="Charming 1BR near Dolores Park",
                    body=_UNIT_BODY))
    persist.delist(db, {630: "expired"})
    _persist(db, mk(pid=631, beds=2, price=3520, title="Charming 1BR near Dolores Park",
                    body=_UNIT_BODY + " Price reduced, motivated owner."))
    g = [r[0] for r in db.execute(
        "SELECT repost_group_id FROM listings WHERE cl_post_id IN (630,631) "
        "ORDER BY cl_post_id")]
    assert g[0] is not None and g[0] == g[1]


def test_rejected_ledger_and_known_ids(db):
    persist.record_rejected(db, 777, Verdict("reject", "rule", "wire_transfer"))
    persist.record_rejected(db, 777, Verdict("reject", "rule", "wire_transfer"))  # idempotent
    _persist(db, mk(pid=1))
    listings, rejected = persist.known_ids(db)
    assert listings == {1} and rejected == {777}
    cnt = db.execute("SELECT count(*) FROM rejected_listings").fetchone()[0]
    assert cnt == 1


def test_scrape_run_lifecycle(db):
    run_id = persist.start_run(db)
    persist.finish_run(db, run_id, "ok", pages=3, new=5, rejected_rule=2, rejected_regate=1)
    row = db.execute(
        "SELECT status, pages_fetched, new_count, rejected_rule, rejected_regate, finished_at "
        "FROM scrape_runs WHERE id=%s", (run_id,)).fetchone()
    assert row[:5] == ("ok", 3, 5, 2, 1) and row[5] is not None


class _FailopenBackend:
    """Stage-2 Backend that fail-opens every listing (simulates a broken CLI)."""

    def classify(self, ctxs):
        return [llm.FAILOPEN] * len(ctxs)


class _CleanBackend:
    """Stage-2 Backend that clears every ambiguous listing (a normal, healthy
    gate) -- used by the parser-drift tests so drift is the only thing that
    can degrade the run."""

    def classify(self, ctxs):
        return [llm.LLMVerdict("clean", 0.9, "clean_signals")] * len(ctxs)


class _LogSpy:
    """Stand-in for pipeline.log: records warning() calls for assertions
    (structlog's PrintLoggerFactory writes straight to stdout, so caplog can't
    intercept it)."""

    def __init__(self):
        self.warnings = []

    def warning(self, event, **kw):
        self.warnings.append((event, kw))

    def info(self, *a, **k):
        pass

    def error(self, *a, **k):
        pass


def test_run_cycle_failopen_marks_run_degraded(db, monkeypatch):
    # A single ambiguous NEW listing (phone + photos) reaches the stage-2 LLM,
    # which fail-opens → admitted unjudged. The cycle must count it and record
    # the run 'degraded' rather than 'ok'. Detail fetch/parse are stubbed so the
    # test exercises the gate/tally/status path, not HTML scraping.
    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=2200)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cozy studio",
                           body="Text me at 415-555-1212 for a tour.", price=2200,
                           beds=0, lat=37.7749, lng=-122.4194, image_count=3)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_FailopenBackend())

    assert res.new == 1 and res.llm_failopen == 1 and res.status == "degraded"
    assert db.execute(
        "SELECT status, llm_failopen FROM scrape_runs WHERE id=%s", (res.run_id,)
    ).fetchone() == ("degraded", 1)


def test_run_cycle_image_hash_missing_marks_run_degraded(db, monkeypatch):
    # A rule-PASS-shaped NEW listing (photos, plausible price, clean text)
    # whose image capture silently failed (every fetch failed -- pipeline's
    # _capture_images is best-effort) demotes to ambiguous 'image_hash_missing'
    # in persist.build_scam_context. The cycle must tally it and record the run
    # 'degraded' rather than 'ok', mirroring the llm_failopen accounting above.
    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=2200)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cozy studio",
                           body="Clean quiet unit, hardwood floors, laundry on site.",
                           price=2200, beds=0, lat=37.7749, lng=-122.4194, image_count=5)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_CleanBackend())

    assert res.new == 1 and res.image_hash_missing_count == 1 and res.status == "degraded"
    assert db.execute(
        "SELECT status, image_hash_missing_count FROM scrape_runs WHERE id=%s", (res.run_id,)
    ).fetchone() == ("degraded", 1)


def test_null_rates_recorded_on_normal_run(db, monkeypatch):
    # review #26: a cleanly parsed listing (every drift-tracked field present)
    # must record an all-zero null_rates row -- the baseline later cycles are
    # compared against.
    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=2200)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cozy 1BR",
                           body=_UNIT_BODY, price=2200, beds=1, baths=1.0, sqft=650,
                           lat=37.7749, lng=-122.4194, image_count=0)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_CleanBackend())

    assert res.status == "ok"
    null_rates = db.execute(
        "SELECT null_rates FROM scrape_runs WHERE id=%s", (res.run_id,)
    ).fetchone()[0]
    assert null_rates == {"price": 0.0, "beds": 0.0, "sqft": 0.0, "lat": 0.0, "lng": 0.0}


def test_run_cycle_records_matview_refresh_success(db, monkeypatch):
    # A clean cycle's post-write refresh succeeds -- must be recorded on the
    # run row, and api.queries.last_run must report the snapshot fresh.
    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=2200)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cozy 1BR",
                           body=_UNIT_BODY, price=2200, beds=1, baths=1.0, sqft=650,
                           lat=37.7749, lng=-122.4194, image_count=0)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_CleanBackend())

    assert res.status == "ok"
    assert db.execute(
        "SELECT matviews_refreshed FROM scrape_runs WHERE id=%s", (res.run_id,)
    ).fetchone()[0] is True
    last = queries.last_run(db)
    assert last["matviews_refreshed"] is True and last["snapshot_stale"] is False


def _boom(conn):
    raise RuntimeError("boom")


def test_run_cycle_records_matview_refresh_failure_without_failing_cycle(db, monkeypatch):
    # A broken refresh (bad matview def, lock contention, ...) must not unwind
    # the cycle's already-committed writes or mark the run 'error' -- the
    # cycle still completes 'ok', just with the refresh outcome recorded so
    # api.queries.last_run can flag the served snapshot as stale even though
    # the scraper itself is healthy.
    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=2200)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cozy 1BR",
                           body=_UNIT_BODY, price=2200, beds=1, baths=1.0, sqft=650,
                           lat=37.7749, lng=-122.4194, image_count=0)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))
    monkeypatch.setattr(pipeline.persist, "refresh_matviews", _boom)

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_CleanBackend())

    assert res.status == "ok"  # refresh failure never escalates to a run failure
    assert db.execute(
        "SELECT new_count, matviews_refreshed FROM scrape_runs WHERE id=%s", (res.run_id,)
    ).fetchone() == (1, False)
    last = queries.last_run(db)
    assert last["status"] == "ok" and last["snapshot_stale"] is True


def test_parser_drift_degrades_run_and_warns(db, monkeypatch):
    # review #26: a renamed price selector NULLs price on every parsed listing
    # this cycle while nothing else looks wrong -- must warn AND degrade the
    # run, judged against a clean prior-run baseline.
    base_item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=2200)
    base_parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cozy 1BR",
                                body=_UNIT_BODY, price=2200, beds=1, baths=1.0, sqft=650,
                                lat=37.7749, lng=-122.4194, image_count=0)
    monkeypatch.setattr(index, "fetch", lambda client: [base_item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: base_parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))
    baseline_res = pipeline.run_cycle(
        client=_FakeClient({"u/1": (200, "<html></html>")}), backend=_CleanBackend())
    assert baseline_res.status == "ok"

    # Same parser, but the price selector now comes back empty for every listing.
    drift_item = IndexItem(cl_post_id=2, subarea="sfc", url="u/2", price=None)
    drift_parsed = ParsedListing(cl_post_id=2, subarea="sfc", url="u/2", title="Sunny 2BR",
                                 body=_UNIT_BODY, price=None, beds=2, baths=1.0, sqft=800,
                                 lat=37.7749, lng=-122.4194, image_count=0)
    monkeypatch.setattr(index, "fetch", lambda client: [drift_item])
    monkeypatch.setattr(detail, "parse", lambda html, it: drift_parsed)
    spy = _LogSpy()
    monkeypatch.setattr(pipeline, "log", spy)

    res = pipeline.run_cycle(
        client=_FakeClient({"u/2": (200, "<html></html>")}), backend=_CleanBackend())

    assert res.status == "degraded"
    assert db.execute(
        "SELECT status, null_rates FROM scrape_runs WHERE id=%s", (res.run_id,)
    ).fetchone() == ("degraded", {"price": 1.0, "beds": 0.0, "sqft": 0.0,
                                  "lat": 0.0, "lng": 0.0})
    assert [kw for event, kw in spy.warnings if event == "parser_drift_suspected"] == [
        {"field": "price", "rate": 1.0, "baseline": 0.0}]


def test_reconcile_orphaned_runs_marks_interrupted(db):
    orphan_id = persist.start_run(db)
    db.commit()
    n = persist.reconcile_orphaned_runs(db)
    db.commit()
    assert n == 1
    row = db.execute(
        "SELECT status, finished_at FROM scrape_runs WHERE id=%s", (orphan_id,)
    ).fetchone()
    assert row == ("interrupted", row[1]) and row[1] is not None
    # Idempotent: nothing left 'running' to reconcile a second time.
    assert persist.reconcile_orphaned_runs(db) == 0


def test_run_cycle_reconciles_orphan_before_starting(db, monkeypatch):
    # A prior process died mid-cycle, leaving its row stuck 'running'. The next
    # cycle (max_instances=1 in the scheduler, so this row is guaranteed an
    # orphan) must reconcile it before minting its own run row.
    orphan_id = persist.start_run(db)
    db.commit()
    monkeypatch.setattr(index, "fetch", lambda client: [])

    res = pipeline.run_cycle(client=_FakeClient({}), backend=_FailopenBackend())

    assert res.run_id != orphan_id and res.status == "ok"
    row = db.execute(
        "SELECT status, finished_at FROM scrape_runs WHERE id=%s", (orphan_id,)
    ).fetchone()
    assert row[0] == "interrupted" and row[1] is not None


def test_run_cycle_skips_when_advisory_lock_held(db, monkeypatch):
    # Simulates a second concurrent scraper process (operator error, a stray
    # container, an overlapping manual run): it already holds the cycle's
    # advisory lock on its own connection, so this call must skip cleanly --
    # no scrape, no new scrape_runs row, no block -- rather than double-write.
    holder = psycopg.connect(settings.database_url, autocommit=True)
    holder.execute("SELECT pg_try_advisory_lock(%s)", (pipeline.SCRAPE_CYCLE_LOCK_KEY,))
    try:
        before = db.execute("SELECT count(*) FROM scrape_runs").fetchone()[0]
        spy = _LogSpy()
        monkeypatch.setattr(pipeline, "log", spy)
        monkeypatch.setattr(
            index, "fetch",
            lambda client: (_ for _ in ()).throw(AssertionError("must not scrape while locked")))

        res = pipeline.run_cycle(client=_FakeClient({}), backend=_FailopenBackend())

        assert res.status == "skipped_locked" and res.run_id is None
        after = db.execute("SELECT count(*) FROM scrape_runs").fetchone()[0]
        assert after == before
        assert any(event == "scrape_cycle_skipped_locked" for event, kw in spy.warnings)
    finally:
        holder.execute("SELECT pg_advisory_unlock(%s)", (pipeline.SCRAPE_CYCLE_LOCK_KEY,))
        holder.close()


def test_run_cycle_releases_lock_after_completion(db, monkeypatch):
    # The normal (lock-free) path must still run a full cycle unchanged, and
    # must release the advisory lock afterward -- otherwise every scheduled
    # run after the first would find the lock still held and starve forever.
    monkeypatch.setattr(index, "fetch", lambda client: [])

    res = pipeline.run_cycle(client=_FakeClient({}), backend=_FailopenBackend())

    assert res.status == "ok" and res.run_id is not None
    probe = psycopg.connect(settings.database_url, autocommit=True)
    try:
        acquired = probe.execute(
            "SELECT pg_try_advisory_lock(%s)", (pipeline.SCRAPE_CYCLE_LOCK_KEY,)
        ).fetchone()[0]
        assert acquired is True
    finally:
        probe.execute("SELECT pg_advisory_unlock(%s)", (pipeline.SCRAPE_CYCLE_LOCK_KEY,))
        probe.close()


class _FakeUrlOpen:
    """Stand-in for urllib.request.urlopen: records requested urls, never
    touches the network. Usable as a context manager (heartbeat.ping's `with`)."""

    def __init__(self):
        self.calls: list[str] = []

    def __call__(self, url, timeout=None):
        self.calls.append(url)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def test_run_cycle_pings_heartbeat_success_when_configured(db, monkeypatch):
    # (a) URL configured + a clean run -> a success ping (no /fail suffix) to
    # exactly that URL.
    fake_urlopen = _FakeUrlOpen()
    monkeypatch.setattr(pipeline.heartbeat.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pipeline, "settings", dataclasses.replace(
        settings, scrape_heartbeat_url="https://hc-ping.com/test-token"))
    monkeypatch.setattr(index, "fetch", lambda client: [])

    res = pipeline.run_cycle(client=_FakeClient({}), backend=_FailopenBackend())

    assert res.status == "ok"
    assert fake_urlopen.calls == ["https://hc-ping.com/test-token"]


def test_run_cycle_no_heartbeat_ping_when_url_unset(db, monkeypatch):
    # (b) URL unset -> no-op: urlopen must never be called at all.
    monkeypatch.setattr(
        pipeline.heartbeat.urllib.request, "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not ping")))
    monkeypatch.setattr(pipeline, "settings",
                        dataclasses.replace(settings, scrape_heartbeat_url=None))
    monkeypatch.setattr(index, "fetch", lambda client: [])

    res = pipeline.run_cycle(client=_FakeClient({}), backend=_FailopenBackend())

    assert res.status == "ok"  # unaffected -- heartbeat was a pure no-op


def test_run_cycle_survives_heartbeat_ping_error(db, monkeypatch):
    # (c) A ping that raises (network down, monitor unreachable) must be
    # swallowed -- it must never fail or alter an otherwise-healthy cycle.
    monkeypatch.setattr(
        pipeline.heartbeat.urllib.request, "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(OSError("monitor unreachable")))
    monkeypatch.setattr(pipeline, "settings", dataclasses.replace(
        settings, scrape_heartbeat_url="https://hc-ping.com/test-token"))
    monkeypatch.setattr(index, "fetch", lambda client: [])

    res = pipeline.run_cycle(client=_FakeClient({}), backend=_FailopenBackend())

    assert res.status == "ok" and res.run_id is not None


def test_run_cycle_hard_failure_pings_heartbeat_fail(db, monkeypatch):
    # (d) An exception that aborts the cycle must ping <URL>/fail before
    # propagating, so a hard failure alerts fast rather than waiting on a
    # missed heartbeat.
    fake_urlopen = _FakeUrlOpen()
    monkeypatch.setattr(pipeline.heartbeat.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pipeline, "settings", dataclasses.replace(
        settings, scrape_heartbeat_url="https://hc-ping.com/test-token"))
    monkeypatch.setattr(
        index, "fetch", lambda client: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        pipeline.run_cycle(client=_FakeClient({}), backend=_FailopenBackend())

    assert fake_urlopen.calls == ["https://hc-ping.com/test-token/fail"]


def test_run_cycle_blocked_pings_heartbeat_fail(db, monkeypatch):
    # Design choice: 'blocked' (repeated 403s, run aborted with nothing
    # written) alerts like a hard failure, not a success -- it completes
    # without raising but is not a healthy cycle.
    fake_urlopen = _FakeUrlOpen()
    monkeypatch.setattr(pipeline.heartbeat.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pipeline, "settings", dataclasses.replace(
        settings, scrape_heartbeat_url="https://hc-ping.com/test-token"))
    monkeypatch.setattr(
        index, "fetch",
        lambda client: (_ for _ in ()).throw(BlockedError("3 consecutive 403s")))

    res = pipeline.run_cycle(client=_FakeClient({}), backend=_FailopenBackend())

    assert res.status == "blocked"
    assert fake_urlopen.calls == ["https://hc-ping.com/test-token/fail"]


def _degraded_cycle(monkeypatch, pid: int, backend):
    """Run one cycle with a single ambiguous NEW listing (ties up the
    rule/gate path the same way test_run_cycle_failopen_marks_run_degraded
    does) so ``backend`` decides whether this cycle comes out 'ok' or
    'degraded'."""
    item = IndexItem(cl_post_id=pid, subarea="sfc", url=f"u/{pid}", price=2200)
    parsed = ParsedListing(cl_post_id=pid, subarea="sfc", url=f"u/{pid}",
                           title="Cozy studio", body="Text me at 415-555-1212 for a tour.",
                           price=2200, beds=0, lat=37.7749, lng=-122.4194, image_count=3)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))
    client = _FakeClient({f"u/{pid}": (200, "<html></html>")})
    return pipeline.run_cycle(client=client, backend=backend)


def _healthy_cycle(monkeypatch, pid: int):
    """Run one cleanly-parsed, non-ambiguous cycle (mirrors
    test_null_rates_recorded_on_normal_run) -- always comes out 'ok'."""
    item = IndexItem(cl_post_id=pid, subarea="sfc", url=f"u/{pid}", price=2200)
    parsed = ParsedListing(cl_post_id=pid, subarea="sfc", url=f"u/{pid}", title="Cozy 1BR",
                           body=_UNIT_BODY, price=2200, beds=1, baths=1.0, sqft=650,
                           lat=37.7749, lng=-122.4194, image_count=0)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))
    client = _FakeClient({f"u/{pid}": (200, "<html></html>")})
    return pipeline.run_cycle(client=client, backend=_CleanBackend())


def test_run_cycle_pings_heartbeat_fail_after_sustained_degraded_streak(db, monkeypatch):
    # A revoked API key / expired claude CLI login fail-opens every ambiguous
    # listing cycle after cycle. One degraded cycle is tolerable (fail-open is
    # by design), but settings.degraded_streak_threshold consecutive ones must
    # flip the heartbeat to /fail -- the missed-checkin monitor can't catch
    # this on its own, since each degraded cycle still completes and would
    # otherwise ping success.
    fake_urlopen = _FakeUrlOpen()
    monkeypatch.setattr(pipeline.heartbeat.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pipeline, "settings", dataclasses.replace(
        settings, scrape_heartbeat_url="https://hc-ping.com/test-token",
        degraded_streak_threshold=2))

    res1 = _degraded_cycle(monkeypatch, 1, _FailopenBackend())
    assert res1.status == "degraded"
    assert fake_urlopen.calls == ["https://hc-ping.com/test-token"]  # 1st: still tolerable

    res2 = _degraded_cycle(monkeypatch, 2, _FailopenBackend())
    assert res2.status == "degraded"
    assert fake_urlopen.calls[-1] == "https://hc-ping.com/test-token/fail"  # 2 straight: alert


def test_run_cycle_pings_heartbeat_success_on_single_degraded_after_healthy(db, monkeypatch):
    # A lone transient degraded cycle following healthy ones must NOT trip the
    # failure signal -- fail-open on one ambiguous listing is normal, expected
    # behavior, not the sustained-blind-gate scenario this alert targets.
    fake_urlopen = _FakeUrlOpen()
    monkeypatch.setattr(pipeline.heartbeat.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pipeline, "settings", dataclasses.replace(
        settings, scrape_heartbeat_url="https://hc-ping.com/test-token",
        degraded_streak_threshold=3))

    for pid in (1, 2):
        res = _healthy_cycle(monkeypatch, pid)
        assert res.status == "ok"

    res = _degraded_cycle(monkeypatch, 3, _FailopenBackend())
    assert res.status == "degraded"
    assert fake_urlopen.calls[-1] == "https://hc-ping.com/test-token"  # no false alarm


def test_refresh_matviews(db):
    _persist(db, mk(pid=1))
    persist.refresh_matviews(db)
    n = db.execute("SELECT count(*) FROM mv_neighborhood_stats").fetchone()[0]
    assert n >= 1


# --- comp median sourcing (bed-adjusted; feeds the stage-1 below-market rule) ---

def _cm(db, hood, beds):
    return persist.comp_median(db, hood, beds, rules.COMP_MIN_SAMPLE,
                               rules.COMP_CITYWIDE_MIN_SAMPLE)


def _ungroup(db):
    """mk()'s default body/coords are identical across 'distinct' comp rows,
    which real repost-matching now correctly collapses into one group. Null it
    so each synthetic comp counts as its own physical unit, as intended."""
    db.execute("UPDATE listings SET repost_group_id = NULL")


def test_comp_median_none_without_beds(db):
    _persist(db, mk(pid=1, beds=1))
    hood = neighborhoods.resolve(db, 37.7749, -122.4194)
    assert _cm(db, hood, None) is None


def test_comp_median_thin_bucket_falls_back_to_none(db):
    # One short of the hood floor AND short of the citywide floor → None.
    for i in range(rules.COMP_MIN_SAMPLE - 1):
        _persist(db, mk(pid=i + 1, price=3000, beds=1))
    hood = neighborhoods.resolve(db, 37.7749, -122.4194)
    assert _cm(db, hood, 1) is None


def test_comp_median_returned_with_enough_comps(db):
    for i, price in enumerate([2000, 3000, 4000, 5000, 6000]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    _ungroup(db)
    hood = neighborhoods.resolve(db, 37.7749, -122.4194)
    comp = _cm(db, hood, 1)
    assert comp is not None and comp.median == 4000 and comp.is_citywide is False


def test_comp_median_citywide_fallback_when_hood_thin(db):
    # Hood bucket has < COMP_MIN_SAMPLE for 2BR, but >= COMP_CITYWIDE_MIN_SAMPLE
    # 2BR comps exist across the city → fall back to the citywide median, flagged.
    a, c = (37.7594, -122.5107), (37.7946, -122.3999)  # Ocean Beach vs FiDi
    hood_a = neighborhoods.resolve(db, *a)
    hood_c = neighborhoods.resolve(db, *c)
    assert hood_a is not None and hood_c is not None and hood_a != hood_c
    for i, price in enumerate([4000, 4100, 4200]):       # thin hood_a bucket
        _persist(db, mk(pid=i + 1, price=price, beds=2, lat=a[0], lng=a[1]))
    for i, price in enumerate([3800, 3900, 4300, 4400, 4500]):  # rest of the city
        _persist(db, mk(pid=100 + i, price=price, beds=2, lat=c[0], lng=c[1]))
    _ungroup(db)
    comp = _cm(db, hood_a, 2)                             # 3 comps → below hood floor
    assert comp is not None and comp.is_citywide is True
    assert 3800 <= comp.median <= 4500


def test_comp_median_is_bed_adjusted(db):
    # Studio comps $2-3k; larger 2BR units $5-9k. A studio must be judged against
    # studio comps, never the all-beds median that the big units would inflate.
    for i, price in enumerate([2000, 2200, 2400, 2600, 2800]):
        _persist(db, mk(pid=i + 1, price=price, beds=0))
    for i, price in enumerate([5000, 6500, 8000, 9000]):
        _persist(db, mk(pid=100 + i, price=price, beds=2))
    _ungroup(db)
    hood = neighborhoods.resolve(db, 37.7749, -122.4194)
    studio_comp = _cm(db, hood, 0)
    assert studio_comp is not None and 2000 <= studio_comp.median <= 3000
    # $2,195 "Remodeled Studio" (real prod false positive) must not be flagged.
    r = rules.evaluate(mk(pid=999, price=2195, beds=0, title="Remodeled Studio"),
                       comp=studio_comp)
    assert r.decision != "reject"


def test_comp_median_dedups_repost_group_to_one_effective_comp(db):
    # Live incident shape: a farm posts the SAME unit twice ($2245 + $2755,
    # shared repost_group_id) inside an otherwise-4-row bucket. Raw rows = 4,
    # but the dupes must collapse to their group's own median (2500) before
    # the bucket median is taken, so the effective comp set is 3 groups, not
    # 4 rows: median([2500, 3000, 3400]) = 3000, n = 3.
    _persist(db, mk(pid=1, price=2245, beds=1))
    _persist(db, mk(pid=2, price=2755, beds=1))
    _persist(db, mk(pid=3, price=3000, beds=1))
    _persist(db, mk(pid=4, price=3400, beds=1))
    _ungroup(db)  # mk()'s identical body/coords would real-match ALL 4 rows
    # gen_random_uuid() is volatile — evaluated per row, so a shared literal is
    # required for both rows to land in the SAME group.
    db.execute("UPDATE listings SET repost_group_id = %s WHERE cl_post_id IN (1, 2)",
              (uuid.uuid4(),))
    hood = neighborhoods.resolve(db, 37.7749, -122.4194)
    n, median = db.execute(
        f"WITH b AS ({comps.hood_beds_median_cte('m')}) "
        f"SELECT n, median FROM b WHERE neighborhood_id = %(hood)s AND beds = 1",
        {"m": 1, "hood": hood},
    ).fetchone()
    assert (n, median) == (3, 3000)
    # min_sample gates on the DISTINCT-group count: 3 groups clears a floor of
    # 3 but not the real COMP_MIN_SAMPLE (4) — a farm's dupes must not
    # manufacture a "mature" bucket from what is really 3 units.
    comp = persist.comp_median(db, hood, 1, hood_min=3, citywide_min=999)
    assert comp is not None and comp.median == 3000 and comp.is_citywide is False
    assert persist.comp_median(db, hood, 1, hood_min=4, citywide_min=999) is None


# --- touch_seen: in-place index price edits (price-cut capture) -----------

def _ph(db, pid=1):
    return [r[0] for r in db.execute(
        "SELECT price FROM price_history WHERE cl_post_id=%s ORDER BY id", (pid,))]


def _listings(db, **kw):
    base = dict(hood=None, beds_min=None, beds_max=None, min_price=None, max_price=None,
                min_sqft=None, has_concession=None, has_price_cut=None,
                first_seen_hours=None, min_dom=None, reposted=None,
                pets=None, laundry_in_unit=None, parking=None, housing_type=None,
                status="all", sort=None, page=1)
    return queries.listings(db, **{**base, **kw})["data"]


def test_touch_seen_index_price_cut_updates_and_surfaces(db):
    _persist(db, mk(pid=1, price=3000))
    persist.touch_seen(db, [(1, 2800)])  # landlord lowered the asking price
    assert db.execute("SELECT price FROM listings WHERE cl_post_id=1").fetchone()[0] == 2800
    assert _ph(db) == [3000, 2800]  # baseline + the new observation
    row = next(r for r in _listings(db, has_price_cut=True) if r["cl_post_id"] == 1)
    assert row["price"] == 2800 and row["price_cut"]["amount"] == -200


def test_touch_seen_unchanged_price_no_history(db):
    _persist(db, mk(pid=1, price=3000))
    persist.touch_seen(db, [(1, 3000)])
    assert _ph(db) == [3000]  # no duplicate observation


def test_touch_seen_out_of_band_price_ignored(db):
    _persist(db, mk(pid=1, price=3000))
    persist.touch_seen(db, [(1, 80000)])  # above the implausible-price ceiling
    assert db.execute("SELECT price FROM listings WHERE cl_post_id=1").fetchone()[0] == 3000
    assert _ph(db) == [3000]


def test_touch_seen_null_index_price_ignored(db):
    _persist(db, mk(pid=1, price=3000))
    persist.touch_seen(db, [(1, None)])
    assert db.execute("SELECT price FROM listings WHERE cl_post_id=1").fetchone()[0] == 3000
    assert _ph(db) == [3000]


def test_touch_seen_rejects_price_edit_above_luxury_cap(db):
    # 1BR cap is 8000; an in-place edit past it must be left unapplied, exactly
    # like an implausible-price out-of-band edit -- not hidden outright (that's
    # regate_over_cap's job next sweep), just not persisted as the new price.
    _persist(db, mk(pid=1, price=3000, beds=1))
    persist.touch_seen(db, [(1, 9000)])
    assert db.execute("SELECT price FROM listings WHERE cl_post_id=1").fetchone()[0] == 3000
    assert _ph(db) == [3000]


# --- D1: a live llm reject must never coexist with a served listing --------

def test_conflicting_llm_reject_excluded_from_list_detail_geo(db):
    """Defense-in-depth guard (queries.NOT_HIDDEN_SQL): even if hidden_at is
    NULL, a cl_post_id with a live stage='llm' rejected_listings row must never
    be servable from list, detail, or geo (D1 -- historically a pre-advisory-
    lock dual-scraper race could accept and llm-reject the same post)."""
    _persist(db, mk(pid=1, price=3000))  # accepted, geocoded, hidden_at NULL
    db.execute(
        "INSERT INTO rejected_listings (cl_post_id, stage, reason_code) "
        "VALUES (1, 'llm', 'x')")
    assert db.execute(
        "SELECT hidden_at FROM listings WHERE cl_post_id=1"
    ).fetchone()[0] is None  # confirms the guard, not hidden_at, does the work

    assert 1 not in {r["cl_post_id"] for r in _listings(db, status="all")}
    assert queries.listing_detail(db, 1) is None
    assert 1 not in {r["cl_post_id"] for r in queries.listings_geo(
        db, beds_min=None, beds_max=None, min_price=None, max_price=None)}


# --- soft-hide: reversible retro-hide for scam-suspect listings -------------

def test_hide_unhide_round_trip(db):
    _persist(db, mk(pid=1, price=3000))
    assert persist.hide_listings(db, [1], "cl_flagged") == [1]
    hidden_at, reason = db.execute(
        "SELECT hidden_at, hidden_reason FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert hidden_at is not None and reason == "cl_flagged"
    # Ledger row (stage 'retro') feeds the scam-rate stat.
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("retro", "cl_flagged")
    assert persist.hide_listings(db, [1], "cl_flagged") == []  # idempotent

    assert persist.unhide_listings(db, [1]) == 1
    hidden_at, reason = db.execute(
        "SELECT hidden_at, hidden_reason FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert hidden_at is None and reason is None
    # Ledger row is deliberately retained as a historical record.
    assert db.execute(
        "SELECT count(*) FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone()[0] == 1


# --- regate_below_market: re-judge listings once their comp bucket fills in ---

def test_regate_hides_stale_below_market_listing(db):
    # Bucket reaches COMP_MIN_SAMPLE normal-priced comps...
    for i, price in enumerate([3000, 3200, 2900, 3100]):
        _persist(db, mk(pid=i + 1, price=price, beds=1))
    # ...plus a scam listing priced <= 25% of the median, ingested when the
    # bucket was one comp short and never re-judged until now.
    _persist(db, mk(pid=99, price=700, beds=1))
    _ungroup(db)
    assert persist.regate_below_market(db) == [99]
    # Soft-hidden, NOT delisted — retro scams must not fake an organic delisting.
    hidden_at, delisted_at = db.execute(
        "SELECT hidden_at, delisted_at FROM listings WHERE cl_post_id=99"
    ).fetchone()
    assert hidden_at is not None and delisted_at is None
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=99"
    ).fetchone() == ("retro", "below_market_scam")
    # Gone from both the active and delisted/gone surfaces, and from comps.
    assert {r["cl_post_id"] for r in _listings(db, status="active")} == {1, 2, 3, 4}
    assert 99 not in {r["cl_post_id"] for r in _listings(db, status="delisted")}
    assert 99 not in {r["cl_post_id"] for r in _listings(db, status="all")}
    assert queries.listing_detail(db, 99) is None
    hood = neighborhoods.resolve(db, 37.7749, -122.4194)
    comps = queries._listing_comps(db, hood, 1, 700)
    assert comps["n"] == 4  # the hidden scam is excluded from the comp sample


def test_regate_inert_on_thin_bucket(db):
    # Including the cheap candidate, the bucket is one short of COMP_MIN_SAMPLE:
    # the gate must stay inert.
    for i in range(rules.COMP_MIN_SAMPLE - 2):
        _persist(db, mk(pid=i + 1, price=3000, beds=1))
    _persist(db, mk(pid=99, price=700, beds=1))
    assert persist.regate_below_market(db) == []
    active = {r[0] for r in db.execute(
        "SELECT cl_post_id FROM listings WHERE delisted_at IS NULL")}
    assert active == {1, 2, 99}


# --- delist reason: harvest Craigslist's removal verdict on delist -----------

_FLAGGED_HTML = "<h2>This posting has been flagged for removal</h2>"
_EXPIRED_HTML = "<h2>This posting has expired</h2>"


class _FakeClient:
    """Stand-in PoliteClient: returns canned responses per url, raises for
    ``fail_urls`` (simulating a fetch failure), and records the urls it fetched."""

    def __init__(self, responses, fail_urls=()):
        self._responses = responses
        self._fail = set(fail_urls)
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        if url in self._fail:
            raise RuntimeError("boom")
        status, html = self._responses[url]
        return SimpleNamespace(status_code=status, text=html)


def _sweep_delist(db, pid):
    """Delist as the sweep does — no reason recorded (URL not re-fetched)."""
    db.execute("UPDATE listings SET delisted_at = now() WHERE cl_post_id = %s", (pid,))


def test_set_delist_reason_only_fills_null(db):
    _persist(db, mk(pid=1)); _sweep_delist(db, 1)
    _persist(db, mk(pid=2))
    db.execute("UPDATE listings SET delisted_at = now(), delist_reason = 'flagged' "
               "WHERE cl_post_id = 2")
    persist.set_delist_reason(db, {1: "expired", 2: "deleted"})
    assert db.execute("SELECT delist_reason FROM listings WHERE cl_post_id=1").fetchone()[0] == "expired"
    # Existing verdict is never clobbered by a stale recheck.
    assert db.execute("SELECT delist_reason FROM listings WHERE cl_post_id=2").fetchone()[0] == "flagged"


def test_delists_needing_reason_bounds(db):
    _persist(db, mk(pid=1)); _sweep_delist(db, 1)                    # recent, NULL → in
    _persist(db, mk(pid=2))
    db.execute("UPDATE listings SET delisted_at = now(), delist_reason = 'expired' "
               "WHERE cl_post_id = 2")                               # has reason → out
    _persist(db, mk(pid=3))
    db.execute("UPDATE listings SET delisted_at = now() - interval '8 days' "
               "WHERE cl_post_id = 3")                               # too old → out
    ids = [pid for pid, _ in persist.delists_needing_reason(db, 20)]
    assert ids == [1]


def test_recheck_records_reason_and_hides_flagged(db):
    _persist(db, mk(pid=1)); _sweep_delist(db, 1)   # community-flagged scam
    _persist(db, mk(pid=2)); _sweep_delist(db, 2)   # innocent expiry
    client = _FakeClient({"u/1": (200, _FLAGGED_HTML), "u/2": (200, _EXPIRED_HTML)})
    assert pipeline._recheck_delist_reasons(client, db) == Counter(flagged=1, expired=1)
    # flagged → reason recorded, soft-hidden, and a 'retro' ledger row for the stat.
    reason, hidden_at, hidden_reason = db.execute(
        "SELECT delist_reason, hidden_at, hidden_reason FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert reason == "flagged" and hidden_at is not None and hidden_reason == "cl_flagged"
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("retro", "cl_flagged")
    # expired → reason only; liveness/visibility untouched (innocent outcome).
    reason, hidden_at = db.execute(
        "SELECT delist_reason, hidden_at FROM listings WHERE cl_post_id=2").fetchone()
    assert reason == "expired" and hidden_at is None


def test_recheck_fetch_failure_leaves_reason_null(db):
    _persist(db, mk(pid=1)); _sweep_delist(db, 1)
    client = _FakeClient({}, fail_urls=["u/1"])
    assert pipeline._recheck_delist_reasons(client, db) == Counter()
    assert db.execute("SELECT delist_reason FROM listings WHERE cl_post_id=1").fetchone()[0] is None


def test_recheck_honors_cap(db, monkeypatch):
    monkeypatch.setattr(pipeline, "settings",
                        dataclasses.replace(pipeline.settings, max_delist_rechecks=2))
    for pid in (1, 2, 3):
        _persist(db, mk(pid=pid)); _sweep_delist(db, pid)
    client = _FakeClient({f"u/{pid}": (200, _EXPIRED_HTML) for pid in (1, 2, 3)})
    pipeline._recheck_delist_reasons(client, db)
    assert len(client.calls) == 2  # cap honored; the third stays reason-less
    assert db.execute(
        "SELECT count(*) FROM listings WHERE delist_reason IS NOT NULL").fetchone()[0] == 2


def test_followup_recheck_picks_up_deferred_delist(db):
    # A recent delist left reason-less last cycle (cap exhausted)...
    _persist(db, mk(pid=1)); _sweep_delist(db, 1)
    assert persist.delists_needing_reason(db, 0) == []  # nothing rechecked under a 0 cap
    assert db.execute("SELECT delist_reason FROM listings WHERE cl_post_id=1").fetchone()[0] is None
    # ...the next cycle's follow-up surfaces and backfills it.
    client = _FakeClient({"u/1": (200, _EXPIRED_HTML)})
    pipeline._recheck_delist_reasons(client, db)
    assert db.execute("SELECT delist_reason FROM listings WHERE cl_post_id=1").fetchone()[0] == "expired"


# --- gate-accuracy: hidden-listing recheck pass -----------------------------

def _hide(db, pid, reason="below_market_scam"):
    persist.hide_listings(db, [pid], reason)


def test_hidden_needing_recheck_selects_hidden_live_only(db):
    _persist(db, mk(pid=1)); _hide(db, 1)              # hidden, live → in
    _persist(db, mk(pid=2))                             # never hidden → out
    _persist(db, mk(pid=3)); _hide(db, 3); _sweep_delist(db, 3)  # hidden AND delisted → out
    ids = [pid for pid, _ in persist.hidden_needing_recheck(db, 20)]
    assert ids == [1]


def test_hidden_needing_recheck_honors_ttl(db):
    _persist(db, mk(pid=1)); _hide(db, 1)
    db.execute("UPDATE listings SET hidden_rechecked_at = now(), "
               "hidden_recheck_outcome = 'live' WHERE cl_post_id = 1")
    assert persist.hidden_needing_recheck(db, 20) == []
    db.execute("UPDATE listings SET hidden_rechecked_at = now() - interval '8 days' "
               "WHERE cl_post_id = 1")
    assert [pid for pid, _ in persist.hidden_needing_recheck(db, 20)] == [1]  # TTL lapsed


def test_hidden_needing_recheck_skips_terminal_outcome(db):
    # A 'live' outcome keeps recurring, but a terminal one stops it for good
    # even once the TTL has lapsed.
    _persist(db, mk(pid=1)); _hide(db, 1)
    db.execute("UPDATE listings SET hidden_rechecked_at = now() - interval '8 days', "
               "hidden_recheck_outcome = 'flagged' WHERE cl_post_id = 1")
    assert persist.hidden_needing_recheck(db, 20) == []


def test_hidden_needing_recheck_excludes_past_max_age(db):
    _persist(db, mk(pid=1)); _hide(db, 1)
    db.execute("UPDATE listings SET hidden_at = now() - interval '46 days' "
               "WHERE cl_post_id = 1")
    assert persist.hidden_needing_recheck(db, 20) == []
    db.execute("UPDATE listings SET hidden_at = now() - interval '44 days' "
               "WHERE cl_post_id = 1")
    assert [pid for pid, _ in persist.hidden_needing_recheck(db, 20)] == [1]


def test_hidden_needing_recheck_cap_and_oldest_first(db):
    for pid in (1, 2, 3):
        _persist(db, mk(pid=pid)); _hide(db, pid)
    db.execute("UPDATE listings SET hidden_at = now() - interval '3 days' WHERE cl_post_id = 3")
    db.execute("UPDATE listings SET hidden_at = now() - interval '2 days' WHERE cl_post_id = 2")
    db.execute("UPDATE listings SET hidden_at = now() - interval '1 days' WHERE cl_post_id = 1")
    ids = [pid for pid, _ in persist.hidden_needing_recheck(db, 2)]
    assert ids == [3, 2]  # cap honored, oldest-hidden first


def test_recheck_hidden_records_outcomes_without_touching_liveness(db):
    _persist(db, mk(pid=1)); _hide(db, 1)   # will still be flagged
    _persist(db, mk(pid=2)); _hide(db, 2)   # will turn out to have expired
    _persist(db, mk(pid=3)); _hide(db, 3)   # still live, no verdict yet
    client = _FakeClient({
        "u/1": (200, _FLAGGED_HTML), "u/2": (200, _EXPIRED_HTML), "u/3": (200, "<html></html>"),
    })
    outcomes = pipeline._recheck_hidden(client, db)
    assert outcomes == {1: "flagged", 2: "expired", 3: "live"}
    rows = {pid: (rechecked is not None, outcome) for pid, rechecked, outcome in db.execute(
        "SELECT cl_post_id, hidden_rechecked_at, hidden_recheck_outcome "
        "FROM listings ORDER BY cl_post_id"
    ).fetchall()}
    assert rows == {1: (True, "flagged"), 2: (True, "expired"), 3: (True, "live")}
    # A recheck never unhides or delists — that's a separate, later concern.
    still_hidden = {r[0] for r in db.execute(
        "SELECT cl_post_id FROM listings WHERE hidden_at IS NOT NULL AND delisted_at IS NULL"
    ).fetchall()}
    assert still_hidden == {1, 2, 3}


def test_recheck_hidden_fetch_failure_leaves_outcome_null(db):
    _persist(db, mk(pid=1)); _hide(db, 1)
    client = _FakeClient({}, fail_urls=["u/1"])
    assert pipeline._recheck_hidden(client, db) == {}
    assert db.execute(
        "SELECT hidden_rechecked_at FROM listings WHERE cl_post_id=1"
    ).fetchone()[0] is None


def test_recheck_hidden_honors_cap(db, monkeypatch):
    monkeypatch.setattr(pipeline, "settings",
                        dataclasses.replace(pipeline.settings, max_hidden_rechecks=2))
    for pid in (1, 2, 3):
        _persist(db, mk(pid=pid)); _hide(db, pid)
    client = _FakeClient({f"u/{pid}": (200, _EXPIRED_HTML) for pid in (1, 2, 3)})
    pipeline._recheck_hidden(client, db)
    assert len(client.calls) == 2
    assert db.execute(
        "SELECT count(*) FROM listings WHERE hidden_rechecked_at IS NOT NULL"
    ).fetchone()[0] == 2


def test_hidden_needing_recheck_includes_quarantine_rows(db):
    # Quarantine rows' recheck outcomes ARE the future hard-reject FP audit
    # data (DESIGN §6) -- persist.hidden_needing_recheck has no hidden_reason
    # filter, so they ride the same per-cycle cap as any other hidden row.
    _persist(db, mk(pid=1))
    persist.quarantine_listings(db, {1: "implausible_price"})
    ids = [pid for pid, _ in persist.hidden_needing_recheck(db, 20)]
    assert ids == [1]


# --- quarantine ingest (DESIGN §6 bounded reversal) -------------------------

class _ScamBackend:
    """Stage-2 Backend that verdicts every ambiguous listing scam (drives an
    llm-stage reject)."""

    def classify(self, ctxs):
        return [llm.LLMVerdict("scam", 0.9, "wire_transfer_signal")] * len(ctxs)


def test_rule_reject_quarantined_persisted_hidden_and_ledgered(db, monkeypatch):
    # Price below the hard floor (GATE_PRICE_MIN=1000) is a rule-stage hard
    # reject -- must now persist + immediately soft-hide, not vanish.
    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=500)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cheap room",
                           body="Great deal, contact for a tour.", price=500,
                           beds=1, lat=37.7749, lng=-122.4194, image_count=2)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_CleanBackend())

    assert res.rejected_rule == 1 and res.new == 0
    row = db.execute(
        "SELECT hidden_at IS NOT NULL, hidden_reason, title FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert row == (True, "quarantine:implausible_price", "Cheap room")
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("rule", "implausible_price")


def test_ingest_reject_and_sweep_hide_land_in_separate_counters(db, monkeypatch):
    # rejected_rule and rejected_regate must stay distinct: an ingest-time rule
    # reject (this cycle's fetch) and a sweep regate-hide (a pre-existing
    # extreme-below-market listing, caught by the same cycle's second-look
    # sweep) are different events and must not be summed into one column.
    for i, price in enumerate([3000, 3200, 2900, 3100]):  # mature hood_a comps
        _persist(db, mk(pid=10 + i, price=price, beds=1))
    _persist(db, mk(pid=99, price=700, beds=1))  # <= 25% of median -> auto-hidden
    db.execute("UPDATE listings SET repost_group_id = NULL")  # keep comps ungrouped
    db.commit()  # run_cycle opens its own connection; commit so it sees the comps

    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=500)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cheap room",
                           body="Great deal, contact for a tour.", price=500,
                           beds=1, lat=37.7749, lng=-122.4194, image_count=2)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_CleanBackend())

    assert res.rejected_rule == 1       # ingest rule reject (cl_post_id=1)
    assert res.rejected_regate == 1     # sweep auto-hide (cl_post_id=99)
    assert db.execute(
        "SELECT rejected_rule, rejected_regate FROM scrape_runs WHERE id=%s",
        (res.run_id,),
    ).fetchone() == (1, 1)


def test_ingest_below_market_reject_matches_sweep_twin(db, monkeypatch):
    # PINS THE below_market_scam ROUTING INVARIANT (regression guard):
    # an ingest-time below_market_scam reject must land EXACTLY like its
    # sweep-time twin (regate.regate_below_market): hidden_reason
    # 'below_market_scam' with NO 'quarantine:' prefix -- unlike every other
    # rule-stage hard reject, which IS quarantined. That makes it exoneration-
    # eligible and counted in gate_accuracy's M2, instead of silently and
    # permanently purged (maintenance.purge_expired_quarantine) unmeasured.
    # This already broke once (fixed by migration 0022_unquarantine_below_
    # market.sql) and is otherwise asserted only in prose across pipeline.py/
    # lifecycle.py/sweep.py/queries.py -- a well-meaning "prefix all rule-
    # rejects with quarantine:" refactor would silently re-break it without
    # this test. Assertions below reference the real reason/prefix constants
    # (not copied literals) so a rename can't silently pass.
    for i, price in enumerate([4500, 4600, 4400, 4700]):  # mature hood_a comps
        _persist(db, mk(pid=10 + i, price=price, beds=1))
    db.execute("UPDATE listings SET repost_group_id = NULL")  # keep comps ungrouped
    db.commit()  # run_cycle opens its own connection; commit so it sees the comps

    # 1000 (>= GATE_PRICE_MIN, so implausible_price never intercepts it) is
    # <= 25% of the 4550 hood median (1137.5) -> below_market_scam auto-reject.
    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=1000)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Sunny 1BR",
                           body="hardwood floors quiet street", price=1000,
                           beds=1, baths=1.0, lat=37.7749, lng=-122.4194, image_count=2)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_CleanBackend())

    assert res.rejected_rule == 1 and res.new == 0
    row = db.execute(
        "SELECT hidden_at IS NOT NULL, hidden_reason FROM listings WHERE cl_post_id=1"
    ).fetchone()
    assert row == (True, rules.BELOW_MARKET_SCAM_REASON)
    assert not row[1].startswith(persist.QUARANTINE_PREFIX)  # NOT quarantine-prefixed
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("rule", rules.BELOW_MARKET_SCAM_REASON)

    # Exoneration-eligible: not excluded by the quarantine-prefix filter (a
    # quarantined row of the same age would be filtered out here).
    candidate_ids = [c[0] for c in persist.exoneration_candidates(db)]
    assert 1 in candidate_ids

    # Counted in M2 -- unlike a quarantine row, which gate_accuracy excludes.
    assert queries.gate_accuracy(db, days=90)["m2_hidden_non_flagged"] == 1

    # Exonerable: the hood median falls enough that 1000 is no longer <= 25%
    # of it (the price fact the reject was based on is gone).
    for pid, price in zip([10, 11, 12, 13], [1200, 1250, 1150, 1300]):
        db.execute("UPDATE listings SET price = %s WHERE cl_post_id = %s", (price, pid))
    assert sweep.exonerate_hidden(db) == [1]
    assert db.execute(
        "SELECT hidden_at IS NULL, exonerated_at IS NOT NULL FROM listings WHERE cl_post_id=1"
    ).fetchone() == (True, True)


def test_llm_reject_never_stored(db, monkeypatch):
    # An ambiguous listing (phone number + photos dodges the no-photos rule
    # reject) that the LLM verdicts scam -- an llm-stage reject, unaffected by
    # the quarantine change: still never persisted, ledger-only.
    item = IndexItem(cl_post_id=1, subarea="sfc", url="u/1", price=2200)
    parsed = ParsedListing(cl_post_id=1, subarea="sfc", url="u/1", title="Cozy studio",
                           body="Text me at 415-555-1212 for a tour.", price=2200,
                           beds=0, lat=37.7749, lng=-122.4194, image_count=3)
    monkeypatch.setattr(index, "fetch", lambda client: [item])
    monkeypatch.setattr(detail, "classify_removal", lambda code, html: detail.UNKNOWN)
    monkeypatch.setattr(detail, "parse", lambda html, it: parsed)
    monkeypatch.setattr(pipeline, "_capture_images", lambda *a, **k: ([], 0))

    client = _FakeClient({"u/1": (200, "<html></html>")})
    res = pipeline.run_cycle(client=client, backend=_ScamBackend())

    assert res.rejected_llm == 1 and res.new == 0
    assert db.execute("SELECT count(*) FROM listings WHERE cl_post_id=1").fetchone()[0] == 0
    assert db.execute(
        "SELECT stage, reason_code FROM rejected_listings WHERE cl_post_id=1"
    ).fetchone() == ("llm", "wire_transfer_signal")
