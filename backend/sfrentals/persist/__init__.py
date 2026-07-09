"""Database writes for the pipeline: diff, upsert, price history, rejected
ledger, repost chaining, lifecycle, and scrape_runs (DESIGN §4 steps 5-10).

Split along seams into submodules (lifecycle/scam_corpus/regate/runs/
matviews); re-exported here so every call site keeps using ``persist.X``
unchanged."""
from __future__ import annotations

from ..config import settings
from .lifecycle import (QUARANTINE_PREFIX, delist, delists_needing_reason,
                        exonerate, exoneration_candidates, hide_listings,
                        hidden_needing_recheck, known_ids, quarantine_listings,
                        record_hidden_recheck, record_rejected, set_delist_reason,
                        sweep_absent, touch_seen, unhide_listings, upsert_listing)
from .matviews import refresh_matviews
from .regate import (comp_median, regate_below_floor, regate_below_market,
                     regate_below_market_citywide, regate_narrative,
                     regate_over_cap)
from .runs import (finish_run, previous_null_rates, record_matview_refresh,
                   reconcile_orphaned_runs, recent_statuses, start_run)
from .scam_corpus import (REPOST_LOOKBACK, backfill_repost_groups,
                          body_dup_signal, build_scam_context,
                          image_dup_signal, match_repost_group,
                          repost_group_shape, repost_group_signal,
                          repost_group_size)

__all__ = [
    "settings",
    # lifecycle
    "known_ids", "touch_seen", "record_rejected", "upsert_listing",
    "hide_listings", "unhide_listings", "quarantine_listings", "QUARANTINE_PREFIX",
    "delist", "sweep_absent",
    "delists_needing_reason", "set_delist_reason",
    "hidden_needing_recheck", "record_hidden_recheck",
    "exoneration_candidates", "exonerate",
    # scam_corpus
    "REPOST_LOOKBACK", "match_repost_group", "backfill_repost_groups",
    "body_dup_signal", "image_dup_signal", "repost_group_signal",
    "repost_group_size", "repost_group_shape", "build_scam_context",
    # regate
    "comp_median", "regate_below_market", "regate_below_market_citywide",
    "regate_over_cap", "regate_below_floor", "regate_narrative",
    # runs
    "reconcile_orphaned_runs", "start_run", "finish_run",
    "previous_null_rates", "record_matview_refresh", "recent_statuses",
    # matviews
    "refresh_matviews",
]
