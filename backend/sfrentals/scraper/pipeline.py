"""Scrape-cycle orchestration (DESIGN §4): index → diff → detail → parse →
scam gate → persist → lifecycle → refresh → record."""
from __future__ import annotations

from dataclasses import dataclass

import structlog

from .. import persist
from ..config import settings
from ..db import connect
from ..geo import neighborhoods
from ..scam import backend as scam_backend
from ..scam import gate, rules
from . import detail, index, repost
from .client import BlockedError, PoliteClient

log = structlog.get_logger(__name__)


@dataclass
class CycleResult:
    run_id: int
    status: str
    pages: int = 0
    new: int = 0
    delisted: int = 0
    rejected_rule: int = 0
    rejected_llm: int = 0
    rejected_regate: int = 0
    parse_errors: int = 0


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
            expired_ids: list[int] = []
            # Fetch + parse all detail pages, then gate them in one batch so the
            # stage-2 LLM resolves every ambiguous listing in a single call.
            parsed_list: list = []
            for it in new_items:
                resp = client.get(it.url)
                res.pages += 1
                if resp.status_code == 404 or detail.is_expired(resp.text):
                    expired_ids.append(it.cl_post_id)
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
            reqs = [(p, persist.comp_median(
                        conn, hoods[p.cl_post_id], p.beds,
                        rules.COMP_MIN_SAMPLE, rules.COMP_CITYWIDE_MIN_SAMPLE))
                    for p in parsed_list]
            verdicts = gate.classify_batch(reqs, backend)
            for parsed, verdict in zip(parsed_list, verdicts):
                if verdict.decision == "reject":
                    persist.record_rejected(conn, parsed.cl_post_id, verdict)
                    if verdict.stage == "rule":
                        res.rejected_rule += 1
                    else:
                        res.rejected_llm += 1
                    continue

                hood_id = hoods[parsed.cl_post_id]
                sig = repost.signature(parsed.lat, parsed.lng, parsed.title, parsed.body)
                group_id = persist.match_repost_group(conn, sig)
                persist.upsert_listing(conn, parsed, hood_id, sig, group_id)
                persisted_ids.append(parsed.cl_post_id)
                res.new += 1

            # Lifecycle: delist expired outright; sweep absent actives.
            res.delisted += persist.delist(conn, expired_ids)
            present_for_lifecycle = present_known + persisted_ids
            res.delisted += persist.sweep_absent(conn, present_for_lifecycle)

            # Re-gate: a comp bucket that was one short of COMP_MIN_SAMPLE at
            # ingest may now be trustworthy (often because this very cycle's
            # new listings filled it in) — catch below-market scams that slid
            # through while the gate was still inert (DESIGN §5 gap fix).
            res.rejected_regate = len(persist.regate_below_market(conn))

            persist.refresh_matviews(conn)
            persist.finish_run(
                conn, run_id, "ok", pages=res.pages, new=res.new,
                delisted=res.delisted,
                rejected_rule=res.rejected_rule + res.rejected_regate,
                rejected_llm=res.rejected_llm, parse_errors=res.parse_errors,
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
            error=error[:2000],
        )
