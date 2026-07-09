"""Scrape-cycle orchestration (DESIGN §4): index → diff → detail → parse →
scam gate → persist → lifecycle → refresh → record."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import structlog

from .. import heartbeat, maintenance, persist, sweep
from ..config import settings
from ..db import connect
from ..geo import neighborhoods
from ..scam import backend as scam_backend
from ..scam import fingerprint, gate, rules
from . import detail, index, repost
from .client import BlockedError, PoliteClient

log = structlog.get_logger(__name__)

# Content-fingerprint capture budget (politeness, settings.images_per_listing /
# image_fetch_budget): dhash at most the first N photos of each NEW listing,
# capped at a per-cycle image-download total.

# Politeness cap (settings.max_delist_rechecks): at most this many delisted-
# listing URL rechecks per cycle. Delists beyond the cap (and any whose
# recheck fetch fails) keep delist_reason NULL and are retried next cycle via
# persist.delists_needing_reason (7-day bound).

# Parser-drift detection (review #26): fields a selector rename could silently
# NULL out. A field's NULL rate is "suspected drift" when it's high in
# absolute terms (settings.drift_abs_threshold) AND has jumped materially over
# the prior run's baseline (settings.drift_jump_threshold).
DRIFT_FIELDS = ("price", "beds", "sqft", "lat", "lng")

# Cross-process mutex (P0 defense-in-depth): guards against two scraper
# processes racing the same database (operator error, a stray container, an
# overlapping manual run) and double-writing. Arbitrary but fixed forever —
# it's just a session-lock identity, not derived from anything.
SCRAPE_CYCLE_LOCK_KEY = 847_362_951_004


def _capture_images(client: PoliteClient, urls: list[str], post_id: int,
                    budget: int) -> tuple[list[int], int]:
    """dhash the first settings.images_per_listing photos within the cycle-wide
    download ``budget``; return (hashes, remaining budget). Budget counts
    attempts (requests made), not successes. Fetch/decode failures are
    non-fatal."""
    n_take = min(len(urls), settings.images_per_listing)
    if n_take > budget:
        log.info("image_budget_truncated", post_id=post_id,
                 cap=settings.image_fetch_budget, dropped=n_take - budget)
        n_take = budget
    hashes: list[int] = []
    for url in urls[:n_take]:
        try:
            content = client.get(url).content
        except Exception as exc:  # noqa: BLE001 — image fetch is best-effort
            log.warning("image_fetch_failed", url=url, err=str(exc))
            continue
        if (h := fingerprint.dhash64(content)) is not None:
            hashes.append(h)
    return hashes, budget - n_take


def _gather_delist_reasons(client: PoliteClient, conn) -> dict[int, str]:
    """Re-fetch recently sweep-delisted listings still missing a removal reason
    (capped at settings.max_delist_rechecks) and return Craigslist's verdict
    per id. Read + network only — no writes, so this is safe to run before the
    write transaction opens. Fetch failures leave the id out of the result for
    a natural retry next cycle."""
    pending = persist.delists_needing_reason(conn, settings.max_delist_rechecks)
    reasons: dict[int, str] = {}
    for post_id, url in pending:
        try:
            resp = client.get(url)
        except BlockedError:
            raise
        except Exception as exc:  # noqa: BLE001 — best-effort; retry next cycle
            log.warning("delist_recheck_failed", post_id=post_id, err=str(exc))
            continue
        reasons[post_id] = detail.classify_removal(resp.status_code, resp.text)
    return reasons


def _apply_delist_reasons(conn, reasons: dict[int, str]) -> Counter:
    """Persist gathered removal verdicts. A 'flagged' verdict is CL's own
    moderation confirming a scam we accepted — the ground-truth label — so
    retro-hide it. Returns a tally of the reasons recorded."""
    persist.set_delist_reason(conn, reasons)
    flagged = [pid for pid, r in reasons.items() if r == detail.FLAGGED]
    for pid in persist.hide_listings(conn, flagged, "cl_flagged"):
        log.info("cl_flagged_scam", post_id=pid)  # ground-truth scam label
    return Counter(reasons.values())


def _recheck_delist_reasons(client: PoliteClient, conn) -> Counter:
    """Gather + apply in one shot, on a single connection (used directly by
    tests, and anywhere the gather/apply split isn't needed)."""
    return _apply_delist_reasons(conn, _gather_delist_reasons(client, conn))


def _gather_hidden_rechecks(client: PoliteClient, conn) -> dict[int, str]:
    """Gate-accuracy pass (§6): re-fetch hidden-but-still-live listings due a
    recheck (capped at settings.max_hidden_rechecks) and return CL's current
    verdict per id -- a live/unrecognized page maps to 'live', everything else
    is detail.classify_removal's reason verbatim. Read + network only, so this
    runs alongside the delist-reason gather, before the write transaction
    opens. Fetch failures leave the id out for a natural retry next cycle."""
    pending = persist.hidden_needing_recheck(conn, settings.max_hidden_rechecks)
    outcomes: dict[int, str] = {}
    for post_id, url in pending:
        try:
            resp = client.get(url)
        except BlockedError:
            raise
        except Exception as exc:  # noqa: BLE001 — best-effort; retry next cycle
            log.warning("hidden_recheck_failed", post_id=post_id, err=str(exc))
            continue
        reason = detail.classify_removal(resp.status_code, resp.text)
        outcomes[post_id] = "live" if reason == detail.UNKNOWN else reason
    return outcomes


def _recheck_hidden(client: PoliteClient, conn) -> dict[int, str]:
    """Gather + apply in one shot (used directly by tests)."""
    outcomes = _gather_hidden_rechecks(client, conn)
    persist.record_hidden_recheck(conn, outcomes)
    return outcomes


def _null_rates(parsed_list: list) -> dict[str, float]:
    """Per-field NULL fraction over this cycle's freshly parsed listings -- the
    signal a renamed parser selector would corrupt while the run still looks
    healthy. Empty with no new listings this cycle (no signal, not a 0% floor)."""
    if not parsed_list:
        return {}
    n = len(parsed_list)
    return {f: sum(getattr(p, f) is None for p in parsed_list) / n
            for f in DRIFT_FIELDS}


def _drifted_fields(rates: dict[str, float],
                    baseline: dict[str, float] | None) -> list[str]:
    """Fields whose NULL rate looks like parser drift this cycle: high in
    absolute terms, and -- once a baseline exists -- materially above it (a
    field that's always sparse, e.g. sqft, isn't drift on its own). With no
    baseline (first run, or pre-migration history), the absolute check alone
    decides."""
    drifted = []
    for name, rate in rates.items():
        if rate < settings.drift_abs_threshold:
            continue
        base = 0.0 if baseline is None else baseline.get(name, 0.0)
        if baseline is None or rate >= base + settings.drift_jump_threshold:
            drifted.append(name)
    return drifted


@dataclass
class CycleResult:
    run_id: int | None  # None when a concurrent cycle held the lock (nothing ran)
    status: str
    pages: int = 0
    new: int = 0
    delisted: int = 0
    rejected_rule: int = 0
    rejected_llm: int = 0
    rejected_regate: int = 0  # total sweep hides (auto + citywide + cap + floor + narrative + ring + llm), for scrape_runs
    regate_auto: int = 0      # extreme-tier deterministic hides (hood tier)
    regate_citywide: int = 0  # extreme-tier deterministic hides (citywide soft-floor band)
    regate_cap: int = 0       # per-bedroom luxury-cap deterministic hides
    regate_floor: int = 0     # per-bedroom hard-floor deterministic hides
    regate_narrative: int = 0  # scam-narrative/contact-tell deterministic hides
    regate_ring: int = 0      # CL-flagged near-dup siblings condemned
    regate_llm_reviewed: int = 0
    regate_llm_hidden: int = 0
    llm_failopen: int = 0     # ambiguous rows admitted unjudged (gate was blind)
    image_hash_missing_count: int = 0  # rule-PASS rows demoted: photos claimed, no hashes captured
    parse_errors: int = 0
    delist_reasons: dict[str, int] = field(default_factory=dict)
    cl_flagged_count: int = 0       # gate-accuracy M1: retro-hidden as cl_flagged this cycle
    hidden_rechecked_count: int = 0  # gate-accuracy M2: hidden-recheck outcomes recorded
    exonerated_count: int = 0        # wrongly hidden listings self-healed this cycle


@dataclass
class _Gathered:
    """Output of the network/LLM phase — everything the write phase needs, with
    no DB transaction held open while it was produced."""
    items: list                        # full index page (for touch_seen)
    listing_ids: set[int]              # known ids at diff time (for touch_seen)
    present_known: list[int]
    removed: dict[int, str]
    parsed_list: list
    hoods: dict[int, int | None]
    sigs: dict[int, str | None]
    verdicts: list
    img_hashes: dict[int, list[int]]
    delist_reasons: dict[int, str]     # gathered, not yet persisted
    null_rates: dict[str, float]       # per-field NULL fraction (parser drift)
    hidden_recheck_outcomes: dict[int, str]  # gate-accuracy: gathered, not yet persisted
    image_hash_missing_count: int      # rows demoted by build_scam_context (blind image-dup signal)


def _sustained_degraded(dsn: str | None, res: CycleResult) -> bool:
    """True once this cycle's own 'degraded' status extends an unbroken streak
    of settings.degraded_streak_threshold consecutive scrape_runs (this one
    included) -- the signal a single transient fail-open cycle deliberately
    doesn't trip. Reads scrape_runs.status directly rather than re-deriving
    from llm_failopen/image_hash_missing_count: 'degraded' is already the
    persisted union of every less-trustworthy-cycle cause (gate fail-open,
    blind image-dup signal, parser drift)."""
    if res.status != "degraded" or res.run_id is None:
        return False
    n = settings.degraded_streak_threshold
    with connect(dsn, autocommit=True) as conn:
        statuses = persist.recent_statuses(conn, res.run_id, n)
    return len(statuses) >= n and all(s == "degraded" for s in statuses)


def run_cycle(client: PoliteClient | None = None, backend=None,
              dsn: str | None = None) -> CycleResult:
    """Run one full scrape cycle. Uses its own PoliteClient if none supplied.

    Guarded by a session-level pg_try_advisory_lock (SCRAPE_CYCLE_LOCK_KEY)
    held on a dedicated connection for the whole cycle, so at most one cycle
    runs against a given database at a time. If another process already holds
    it, this call logs a warning and returns immediately — no run row is
    created, no scraping or writes happen, so a skip is never mistaken for a
    (non-)run in scrape_runs.

    Best-effort dead-man's-switch heartbeat (heartbeat.py, settings.
    scrape_heartbeat_url) fires on every genuinely completed cycle -- never on
    a skipped_locked early return, since nothing ran. See inline comments below
    for the ok/blocked/exception -> success/fail mapping, and
    _sustained_degraded for the one case that flips a completed, persisted run
    from success to failure: the scam gate silently fail-opening for
    settings.degraded_streak_threshold consecutive cycles running."""
    own_client = client is None
    client = client or PoliteClient()
    backend = backend or scam_backend.resolve()
    try:
        with connect(dsn, autocommit=True) as lock_conn:
            acquired = lock_conn.execute(
                "SELECT pg_try_advisory_lock(%s)", (SCRAPE_CYCLE_LOCK_KEY,)
            ).fetchone()[0]
            if not acquired:
                log.warning("scrape_cycle_skipped_locked", key=SCRAPE_CYCLE_LOCK_KEY)
                return CycleResult(run_id=None, status="skipped_locked")
            try:
                try:
                    res = _run(client, backend, dsn)
                except Exception:
                    # Hard failure: nothing this cycle can be trusted. Alert fast
                    # via /fail rather than waiting on a missed heartbeat.
                    heartbeat.ping(settings.scrape_heartbeat_url, ok=False, name="scrape")
                    raise
                # 'blocked' aborted without writing anything this cycle (repeated
                # 403s) -- alert like a hard failure. 'ok'/'degraded' both
                # completed and persisted data (degraded just means the scam
                # gate or parser was less trustworthy this cycle, not that the
                # process died) -- ping success, UNLESS 'degraded' has now run
                # settings.degraded_streak_threshold cycles straight: fail-open
                # is by design for one bad cycle, but a sustained streak means
                # the gate has likely been silently rules-only for hours (a
                # revoked API key, an expired claude CLI login) -- exactly the
                # scenario a missed-heartbeat monitor can't catch, since each
                # degraded run still completes and would otherwise ping success.
                heartbeat.ping(settings.scrape_heartbeat_url,
                               ok=(res.status != "blocked"
                                   and not _sustained_degraded(dsn, res)),
                               name="scrape")
                return res
            finally:
                lock_conn.execute("SELECT pg_advisory_unlock(%s)", (SCRAPE_CYCLE_LOCK_KEY,))
    finally:
        if own_client:
            client.__exit__(None, None, None)


def _run(client: PoliteClient, backend, dsn: str | None) -> CycleResult:
    # Own short transaction, committed immediately: the run row must be visible
    # as 'running' BEFORE the slow network/LLM phase starts, so a crash mid-cycle
    # leaves an orphan for the next cycle's reconcile to find (not silence).
    with connect(dsn) as conn:
        persist.reconcile_orphaned_runs(conn)
        run_id = persist.start_run(conn)
        conn.commit()
    res = CycleResult(run_id=run_id, status="ok")

    try:
        gathered = _gather(client, backend, dsn, res)
        _persist_cycle(dsn, run_id, res, backend, gathered)
        _try_refresh_matviews(dsn, run_id)
        log.info("cycle_ok", **res.__dict__)
        return res

    except BlockedError as exc:
        res.status = "blocked"
        _fail(dsn, run_id, res, str(exc))
        log.error("cycle_blocked", err=str(exc))
        return res
    except Exception as exc:  # record run as errored, then re-raise
        res.status = "error"
        _fail(dsn, run_id, res, str(exc))
        log.error("cycle_error", err=str(exc))
        raise


def _gather(client: PoliteClient, backend, dsn: str | None,
           res: CycleResult) -> _Gathered:
    """Network + LLM phase: index diff, detail fetch, scam gate. Runs on an
    autocommit connection (read-only — commits per statement, never idle mid-
    transaction) so no DB transaction is ever held open across a network call."""
    with connect(dsn, autocommit=True) as conn:
        items = index.dedupe(index.fetch(client))
        res.pages += 1
        listing_ids, rejected_ids = persist.known_ids(conn)

        index_ids = {it.cl_post_id for it in items}
        present_known = list(index_ids & listing_ids)
        new_items = [it for it in items
                     if it.cl_post_id not in listing_ids
                     and it.cl_post_id not in rejected_ids]
        log.info("diff", index=len(index_ids), new=len(new_items),
                 known=len(present_known))

        # Removal verdicts for NEW listings already gone at fetch time
        # ({cl_post_id: reason}); the HTML is in hand, so classify it now.
        removed: dict[int, str] = {}
        # Fetch + parse all detail pages, then gate them in one batch so the
        # stage-2 LLM resolves every ambiguous listing in a single call.
        parsed_list: list = []
        for it in new_items:
            resp = client.get(it.url)
            res.pages += 1
            reason = detail.classify_removal(resp.status_code, resp.text)
            if reason != detail.UNKNOWN:
                removed[it.cl_post_id] = reason
                continue
            try:
                parsed_list.append(detail.parse(resp.text, it))
            except ValueError as exc:
                res.parse_errors += 1
                log.warning("parse_error", post_id=it.cl_post_id, err=str(exc))

        null_rates = _null_rates(parsed_list)

        # Resolve neighborhood + comp median up front so the below-market
        # rule has context; reuse the hood on persist (no second lookup).
        hoods = {
            p.cl_post_id: (neighborhoods.resolve(conn, p.lat, p.lng)
                           if p.lat is not None and p.lng is not None else None)
            for p in parsed_list
        }
        comps = {p.cl_post_id: persist.comp_median(
                    conn, hoods[p.cl_post_id], p.beds,
                    rules.COMP_MIN_SAMPLE, rules.COMP_CITYWIDE_MIN_SAMPLE)
                 for p in parsed_list}
        rule_results = {p.cl_post_id: rules.evaluate(p, comps[p.cl_post_id])
                        for p in parsed_list}
        sigs = {p.cl_post_id: repost.signature(p.lat, p.lng, p.title, p.body)
                for p in parsed_list}

        # Capture image dhashes up front for every non-rule-rejected listing:
        # build_scam_context's image-dup signal now runs for pass AND ambiguous
        # rows (a farm-shaped PASS demotes to ambiguous), and persisted rows
        # reuse the hashes (no re-download). Rule-rejected rows are quarantined
        # (persisted, immediately hidden — DESIGN §6) rather than gated further,
        # so they still don't spend the image budget; their stored fingerprint
        # is body simhash/signature only, no image hashes.
        img_budget = settings.image_fetch_budget  # per-cycle image-download allowance
        img_hashes: dict[int, list[int]] = {}
        for p in parsed_list:
            if rule_results[p.cl_post_id].decision == "reject":
                continue
            img_hashes[p.cl_post_id], img_budget = _capture_images(
                client, p.image_urls, p.cl_post_id, img_budget)

        contexts = [
            persist.build_scam_context(
                conn, p, comps[p.cl_post_id], rule_results[p.cl_post_id],
                signature=sigs[p.cl_post_id],
                image_hashes=img_hashes.get(p.cl_post_id))
            for p in parsed_list
        ]
        # A rule-PASS demoted to 'image_hash_missing' means every image fetch
        # for that listing failed (photos claimed, nothing hashed) -- tallied
        # here (before demote_batch_duplicates, which only ever touches rows
        # still 'pass', so it can't affect this count either way).
        image_hash_missing_count = sum(
            1 for c in contexts if c.rule.reason_code == "image_hash_missing")

        # Same-cycle template-farm twins: neither has persisted yet when the
        # DB-side corpus queries above ran, so they can't see each other there.
        # This pure in-memory pass reuses this cycle's own fingerprints to
        # catch that gap (demotes still-PASS rows only -- composes with the
        # DB-side demotion above rather than double-demoting).
        fingerprint.demote_batch_duplicates(parsed_list, contexts, hoods, sigs, img_hashes)
        verdicts = gate.classify_batch(contexts, backend)

        # Recently sweep-delisted listings still missing a reason: gather CL's
        # verdict now (network) so the write phase only has to persist it.
        # Only sees delists from PRIOR cycles here — this cycle's own
        # sweep_absent delists (below) wait for next cycle's gather, within the
        # 7-day self-healing bound documented on delists_needing_reason.
        delist_reasons = _gather_delist_reasons(client, conn)

        # Gate-accuracy pass (§6): CL verdicts for hidden-but-still-live rows
        # due a recheck. Same read-only/network-only shape as the delist-reason
        # gather above.
        hidden_recheck_outcomes = _gather_hidden_rechecks(client, conn)

    return _Gathered(
        items=items, listing_ids=listing_ids, present_known=present_known,
        removed=removed, parsed_list=parsed_list, hoods=hoods, sigs=sigs,
        verdicts=verdicts, img_hashes=img_hashes, delist_reasons=delist_reasons,
        null_rates=null_rates, hidden_recheck_outcomes=hidden_recheck_outcomes,
        image_hash_missing_count=image_hash_missing_count,
    )


def _persist_cycle(dsn: str | None, run_id: int, res: CycleResult, backend,
                   g: _Gathered) -> None:
    """Short, atomic write transaction: upserts, lifecycle, sweep, finish_run.
    No network happens here — everything network-bound was gathered already."""
    with connect(dsn) as conn:
        # Carry index price so in-place edits update listings + price_history.
        persist.touch_seen(conn, [(it.cl_post_id, it.price) for it in g.items
                                  if it.cl_post_id in g.listing_ids])

        persisted_ids: list[int] = []
        quarantine_reasons: dict[int, str] = {}  # id -> rule reason_code, this cycle's rule-rejects
        below_market_ids: list[int] = []  # ingest-time below_market_scam: hidden like its sweep twin, not quarantined (see below)
        below_market_citywide_ids: list[int] = []  # ingest-time below_market_citywide_scam: same treatment, mirrored
        for parsed, verdict in zip(g.parsed_list, g.verdicts):
            if verdict.decision == "reject":
                persist.record_rejected(conn, parsed.cl_post_id, verdict)
                if verdict.stage == "rule":
                    res.rejected_rule += 1
                    # Bounded reversal of DESIGN §6: a rule-stage hard reject is
                    # persisted (not discarded) and, right below, immediately
                    # soft-hidden 'quarantine:<reason_code>' — auditable/
                    # recoverable for quarantine_ttl_days, then hard-deleted
                    # (maintenance.purge_expired_quarantine). LLM-stage rejects
                    # are unaffected: never stored, as before.
                    #
                    # below_market_scam (and its citywide soft-floor-band
                    # twin, below_market_citywide_scam) are the exception:
                    # each is the same comps rule regate.regate_below_market /
                    # regate_below_market_citywide re-runs every sweep, just
                    # evaluated a cycle earlier. Quarantining either would make
                    # an identical judgment invisible to gate_accuracy's M2 and
                    # permanently unrecoverable (TTL purge) when caught at
                    # ingest, but auditable and self-healing when caught a
                    # cycle later — so route both through their own plain,
                    # unprefixed hide instead, below, matching their sweep
                    # twins exactly (same reason strings sweep.exonerate_
                    # hidden already special-cases).
                    body_simhash = fingerprint.simhash64(parsed.body or "")
                    hood_id = g.hoods[parsed.cl_post_id]
                    sig = g.sigs[parsed.cl_post_id]
                    group_id = persist.match_repost_group(conn, sig, parsed.price, parsed.beds)
                    persist.upsert_listing(conn, parsed, hood_id, sig, group_id,
                                           body_simhash, [])  # no image budget spent
                    persisted_ids.append(parsed.cl_post_id)  # present this cycle
                    if verdict.reason_code == rules.BELOW_MARKET_SCAM_REASON:
                        below_market_ids.append(parsed.cl_post_id)
                    elif verdict.reason_code == rules.BELOW_MARKET_CITYWIDE_SCAM_REASON:
                        below_market_citywide_ids.append(parsed.cl_post_id)
                    else:
                        quarantine_reasons[parsed.cl_post_id] = verdict.reason_code
                else:
                    res.rejected_llm += 1
                continue
            if verdict.reason_code == gate.FAILOPEN_REASON:
                res.llm_failopen += 1  # admitted unjudged — gate was blind

            # Content fingerprints (SIGNALS only): simhash the body; images
            # were dhashed up front and are reused here.
            body_simhash = fingerprint.simhash64(parsed.body or "")
            hood_id = g.hoods[parsed.cl_post_id]
            sig = g.sigs[parsed.cl_post_id]
            group_id = persist.match_repost_group(conn, sig, parsed.price, parsed.beds)
            persist.upsert_listing(conn, parsed, hood_id, sig, group_id,
                                   body_simhash,
                                   g.img_hashes.get(parsed.cl_post_id, []))
            persisted_ids.append(parsed.cl_post_id)
            res.new += 1

        # Quarantine-hide before lifecycle/sweep run below: every sweep pass
        # already filters hidden_at IS NULL, so hiding first (rather than after)
        # keeps a freshly persisted rule-reject from being momentarily visible
        # to this same cycle's regate/ring/band passes.
        persist.quarantine_listings(conn, quarantine_reasons)
        persist.hide_listings(conn, below_market_ids, rules.BELOW_MARKET_SCAM_REASON)
        persist.hide_listings(conn, below_market_citywide_ids,
                              rules.BELOW_MARKET_CITYWIDE_SCAM_REASON)

        # Lifecycle: delist removed listings outright (reason in hand); sweep
        # absent actives, then persist the delist-reason recheck gathered
        # earlier — 'flagged' verdicts feed the scam ground-truth labels.
        res.delisted += persist.delist(conn, g.removed)
        present_for_lifecycle = g.present_known + persisted_ids
        res.delisted += persist.sweep_absent(conn, present_for_lifecycle)
        reason_counts = Counter(g.removed.values())
        # Gate-accuracy M1: every id in g.delist_reasons has delist_reason NULL
        # (that's how delists_needing_reason selects it), so a 'flagged' verdict
        # here can only be recorded once ever -- this count IS the number newly
        # retro-hidden as cl_flagged by the _apply_delist_reasons call below.
        res.cl_flagged_count = sum(
            1 for r in g.delist_reasons.values() if r == detail.FLAGGED)
        reason_counts += _apply_delist_reasons(conn, g.delist_reasons)
        res.delist_reasons = dict(reason_counts)

        # Gate-accuracy M2: persist this cycle's hidden-recheck outcomes.
        persist.record_hidden_recheck(conn, g.hidden_recheck_outcomes)
        res.hidden_rechecked_count = len(g.hidden_recheck_outcomes)

        # Second-look sweep: re-judge already-accepted listings against
        # matured comps, CL ground-truth flags, and grown dup clusters
        # (DESIGN §5 gap fix). Cheapest-first — extreme-tier auto-hide, ring
        # condemnation, then the batched LLM band review — so the LLM never
        # re-reviews a row the free passes already hid.
        sr = sweep.run_sweep(conn, backend)
        res.regate_auto = sr.auto_hidden
        res.regate_citywide = sr.citywide_hidden
        res.regate_cap = sr.cap_hidden
        res.regate_floor = sr.floor_hidden
        res.regate_narrative = sr.narrative_hidden
        res.regate_ring = sr.ring_hidden
        res.regate_llm_reviewed = sr.llm_reviewed
        res.regate_llm_hidden = sr.llm_hidden
        res.rejected_regate = (sr.auto_hidden + sr.citywide_hidden + sr.cap_hidden
                               + sr.floor_hidden + sr.narrative_hidden
                               + sr.ring_hidden + sr.llm_hidden)
        res.llm_failopen += sr.llm_failopen
        res.exonerated_count = sr.exonerated

        # Quarantine TTL purge (DESIGN §6): cheap, bounded DELETE of quarantine
        # rows past quarantine_ttl_days. Same connection/transaction as
        # everything else this cycle — also exposed manually via
        # `python -m sfrentals.maintenance --purge-quarantine` (maintenance.py).
        maintenance.purge_expired_quarantine(conn)

        res.image_hash_missing_count = g.image_hash_missing_count

        # A blind gate admitted ambiguous listings unjudged this cycle, or the
        # image-dup signal went blind for one or more rows (every image fetch
        # failed) — either way the run "succeeded" but its scam verdicts are
        # untrustworthy, so degrade (blocked/error keep precedence, set in the
        # except handlers in _run).
        res.status = "degraded" if (res.llm_failopen
                                    or res.image_hash_missing_count) else "ok"

        # Parser-drift check (review #26): a renamed selector can NULL a field
        # on every parsed listing while the cycle otherwise looks healthy.
        # Compare this cycle's rates against the last completed run's baseline.
        baseline = persist.previous_null_rates(conn, run_id)
        for f in _drifted_fields(g.null_rates, baseline):
            log.warning("parser_drift_suspected", field=f, rate=g.null_rates[f],
                       baseline=(baseline or {}).get(f, 0.0))
            res.status = "degraded"

        persist.finish_run(
            conn, run_id, res.status, pages=res.pages, new=res.new,
            delisted=res.delisted,
            rejected_rule=res.rejected_rule, rejected_regate=res.rejected_regate,
            rejected_llm=res.rejected_llm, parse_errors=res.parse_errors,
            llm_failopen=res.llm_failopen, null_rates=g.null_rates,
            cl_flagged_count=res.cl_flagged_count,
            hidden_rechecked_count=res.hidden_rechecked_count,
            image_hash_missing_count=res.image_hash_missing_count,
            exonerated_count=res.exonerated_count,
        )


def _try_refresh_matviews(dsn: str | None, run_id: int) -> None:
    """Refresh on its own connection/transaction, opened only after the write
    transaction above has already committed. Matviews are derived caches, not
    cycle data: a refresh failure (or its non-concurrent-fallback rollback,
    see persist.refresh_matviews) can therefore only ever discard this refresh
    attempt — never the cycle's already-committed writes — and is logged, not
    escalated to a run failure. The outcome is still recorded on the run row
    (matviews_refreshed) so api.queries.last_run can tell the difference
    between a healthy scraper and a healthy scraper serving a stale snapshot —
    this function must never raise, whatever happens."""
    try:
        with connect(dsn) as conn:
            persist.refresh_matviews(conn)
            persist.record_matview_refresh(conn, run_id, True)
        return
    except Exception as exc:  # noqa: BLE001 — staleness is logged, not fatal
        log.error("matview_refresh_failed", run_id=run_id, err=str(exc))
    try:
        with connect(dsn) as conn:
            persist.record_matview_refresh(conn, run_id, False)
    except Exception as exc:  # noqa: BLE001 — best-effort flag write only
        log.error("matview_refresh_flag_write_failed", run_id=run_id, err=str(exc))


def _fail(dsn, run_id, res: CycleResult, error: str) -> None:
    with connect(dsn) as conn:
        persist.finish_run(
            conn, run_id, res.status, pages=res.pages, new=res.new,
            delisted=res.delisted,
            rejected_rule=res.rejected_rule, rejected_regate=res.rejected_regate,
            rejected_llm=res.rejected_llm, parse_errors=res.parse_errors,
            llm_failopen=res.llm_failopen,
            image_hash_missing_count=res.image_hash_missing_count,
            error=error[:2000],
        )
