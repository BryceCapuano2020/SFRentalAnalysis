"""Scrape-cycle orchestration (DESIGN §4): index → diff → detail → parse →
scam gate → persist → lifecycle → refresh → record."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import structlog

from .. import persist, sweep
from ..config import settings
from ..db import connect
from ..geo import neighborhoods
from ..scam import backend as scam_backend
from ..scam import fingerprint, gate, rules
from . import detail, index, repost
from .client import BlockedError, PoliteClient

log = structlog.get_logger(__name__)

# Content-fingerprint capture budget (politeness): dhash at most the first
# IMAGES_PER_LISTING photos of each NEW listing, capped at IMAGE_FETCH_BUDGET
# image downloads across the whole cycle.
IMAGES_PER_LISTING = 2
IMAGE_FETCH_BUDGET = 60

# Politeness cap: at most this many delisted-listing URL rechecks per cycle.
# Delists beyond the cap (and any whose recheck fetch fails) keep delist_reason
# NULL and are retried next cycle via persist.delists_needing_reason (7-day bound).
MAX_DELIST_RECHECKS = 20


def _capture_images(client: PoliteClient, urls: list[str], post_id: int,
                    budget: int) -> tuple[list[int], int]:
    """dhash the first IMAGES_PER_LISTING photos within the cycle-wide download
    ``budget``; return (hashes, remaining budget). Budget counts attempts
    (requests made), not successes. Fetch/decode failures are non-fatal."""
    n_take = min(len(urls), IMAGES_PER_LISTING)
    if n_take > budget:
        log.info("image_budget_truncated", post_id=post_id,
                 cap=IMAGE_FETCH_BUDGET, dropped=n_take - budget)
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


def _recheck_delist_reasons(client: PoliteClient, conn) -> Counter:
    """Re-fetch recently sweep-delisted listings still missing a removal reason
    (capped at MAX_DELIST_RECHECKS) and record Craigslist's verdict. A 'flagged'
    verdict is CL's own moderation confirming a scam we accepted — the ground-truth
    label — so retro-hide it. Fetch failures leave the reason NULL for a natural
    retry next cycle. Returns a tally of the reasons recorded."""
    pending = persist.delists_needing_reason(conn, MAX_DELIST_RECHECKS)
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
    persist.set_delist_reason(conn, reasons)
    flagged = [pid for pid, r in reasons.items() if r == detail.FLAGGED]
    for pid in persist.hide_listings(conn, flagged, "cl_flagged"):
        log.info("cl_flagged_scam", post_id=pid)  # ground-truth scam label
    return Counter(reasons.values())


@dataclass
class CycleResult:
    run_id: int
    status: str
    pages: int = 0
    new: int = 0
    delisted: int = 0
    rejected_rule: int = 0
    rejected_llm: int = 0
    rejected_regate: int = 0  # total sweep hides (auto + ring + llm), for scrape_runs
    regate_auto: int = 0      # extreme-tier deterministic hides
    regate_ring: int = 0      # CL-flagged near-dup siblings condemned
    regate_llm_reviewed: int = 0
    regate_llm_hidden: int = 0
    llm_failopen: int = 0     # ambiguous rows admitted unjudged (gate was blind)
    parse_errors: int = 0
    delist_reasons: dict[str, int] = field(default_factory=dict)


def run_cycle(client: PoliteClient | None = None, backend=None,
              dsn: str | None = None) -> CycleResult:
    """Run one full scrape cycle. Uses its own PoliteClient if none supplied."""
    own_client = client is None
    client = client or PoliteClient()
    backend = backend or scam_backend.resolve()
    try:
        return _run(client, backend, dsn)
    finally:
        if own_client:
            client.__exit__(None, None, None)


def _run(client: PoliteClient, backend, dsn: str | None) -> CycleResult:
    with connect(dsn) as conn:
        persist.reconcile_orphaned_runs(conn)
        run_id = persist.start_run(conn)
        conn.commit()
    res = CycleResult(run_id=run_id, status="ok")

    try:
        with connect(dsn) as conn:
            items = index.dedupe(index.fetch(client))
            res.pages += 1
            listing_ids, rejected_ids = persist.known_ids(conn)

            index_ids = {it.cl_post_id for it in items}
            present_known = list(index_ids & listing_ids)
            new_items = [it for it in items
                         if it.cl_post_id not in listing_ids
                         and it.cl_post_id not in rejected_ids]
            # Carry index price so in-place edits update listings + price_history.
            persist.touch_seen(conn, [(it.cl_post_id, it.price) for it in items
                                      if it.cl_post_id in listing_ids])
            log.info("diff", index=len(index_ids), new=len(new_items),
                     known=len(present_known))

            persisted_ids: list[int] = []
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
            # ambiguous rows need them for the image-dup signal, persisted rows
            # reuse them (no re-download). Rule-rejected rows never persist and
            # aren't gated, so they don't spend the budget.
            img_budget = IMAGE_FETCH_BUDGET  # per-cycle image-download allowance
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
            verdicts = gate.classify_batch(contexts, backend)
            for parsed, verdict in zip(parsed_list, verdicts):
                if verdict.decision == "reject":
                    persist.record_rejected(conn, parsed.cl_post_id, verdict)
                    if verdict.stage == "rule":
                        res.rejected_rule += 1
                    else:
                        res.rejected_llm += 1
                    continue
                if verdict.reason_code == gate.FAILOPEN_REASON:
                    res.llm_failopen += 1  # admitted unjudged — gate was blind

                # Content fingerprints (SIGNALS only): simhash the body; images
                # were dhashed up front and are reused here.
                body_simhash = fingerprint.simhash64(parsed.body or "")
                hood_id = hoods[parsed.cl_post_id]
                sig = sigs[parsed.cl_post_id]
                group_id = persist.match_repost_group(conn, sig)
                persist.upsert_listing(conn, parsed, hood_id, sig, group_id,
                                       body_simhash,
                                       img_hashes.get(parsed.cl_post_id, []))
                persisted_ids.append(parsed.cl_post_id)
                res.new += 1

            # Lifecycle: delist removed listings outright (reason in hand); sweep
            # absent actives, then recheck their URLs to recover the reason CL
            # threw away — 'flagged' rechecks feed the scam ground-truth labels.
            res.delisted += persist.delist(conn, removed)
            present_for_lifecycle = present_known + persisted_ids
            res.delisted += persist.sweep_absent(conn, present_for_lifecycle)
            reason_counts = Counter(removed.values())
            reason_counts += _recheck_delist_reasons(client, conn)
            res.delist_reasons = dict(reason_counts)

            # Second-look sweep: re-judge already-accepted listings against
            # matured comps, CL ground-truth flags, and grown dup clusters
            # (DESIGN §5 gap fix). Cheapest-first — extreme-tier auto-hide, ring
            # condemnation, then the batched LLM band review — so the LLM never
            # re-reviews a row the free passes already hid.
            sr = sweep.run_sweep(conn, backend)
            res.regate_auto = sr.auto_hidden
            res.regate_ring = sr.ring_hidden
            res.regate_llm_reviewed = sr.llm_reviewed
            res.regate_llm_hidden = sr.llm_hidden
            res.rejected_regate = sr.auto_hidden + sr.ring_hidden + sr.llm_hidden
            res.llm_failopen += sr.llm_failopen

            # A blind gate admitted ambiguous listings unjudged this cycle — the
            # run "succeeded" but its scam verdicts are untrustworthy, so degrade
            # (blocked/error keep precedence, set in the except handlers below).
            res.status = "degraded" if res.llm_failopen else "ok"
            persist.refresh_matviews(conn)
            persist.finish_run(
                conn, run_id, res.status, pages=res.pages, new=res.new,
                delisted=res.delisted,
                rejected_rule=res.rejected_rule + res.rejected_regate,
                rejected_llm=res.rejected_llm, parse_errors=res.parse_errors,
                llm_failopen=res.llm_failopen,
            )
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


def _fail(dsn, run_id, res: CycleResult, error: str) -> None:
    with connect(dsn) as conn:
        persist.finish_run(
            conn, run_id, res.status, pages=res.pages, new=res.new,
            delisted=res.delisted,
            rejected_rule=res.rejected_rule + res.rejected_regate,
            rejected_llm=res.rejected_llm, parse_errors=res.parse_errors,
            llm_failopen=res.llm_failopen, error=error[:2000],
        )
