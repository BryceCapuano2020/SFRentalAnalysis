"""scrape_runs bookkeeping: start/finish, orphan reconciliation, and the
parser-drift null-rate baseline (DESIGN §4 step 10)."""
from __future__ import annotations

import json

import psycopg


def reconcile_orphaned_runs(conn: psycopg.Connection) -> int:
    """Flip any 'running' row left over from a crashed process to 'interrupted'.
    Safe to call at the start of every cycle: the scheduler runs with
    max_instances=1, so a 'running' row seen here can only be an orphan from a
    process that died before reaching finish_run."""
    cur = conn.execute(
        "UPDATE scrape_runs SET status = 'interrupted', "
        "finished_at = COALESCE(finished_at, now()) WHERE status = 'running'"
    )
    return cur.rowcount


def start_run(conn: psycopg.Connection) -> int:
    return conn.execute(
        "INSERT INTO scrape_runs (started_at, status) VALUES (now(), 'running') "
        "RETURNING id"
    ).fetchone()[0]


def finish_run(conn: psycopg.Connection, run_id: int, status: str,
               *, pages: int = 0, new: int = 0, delisted: int = 0,
               rejected_rule: int = 0, rejected_regate: int = 0,
               rejected_llm: int = 0,
               parse_errors: int = 0, llm_failopen: int = 0,
               cl_flagged_count: int = 0, hidden_rechecked_count: int = 0,
               image_hash_missing_count: int = 0, exonerated_count: int = 0,
               null_rates: dict[str, float] | None = None,
               error: str | None = None) -> None:
    conn.execute(
        "UPDATE scrape_runs SET finished_at = now(), status = %s, pages_fetched = %s, "
        "new_count = %s, delisted_count = %s, rejected_rule = %s, "
        "rejected_regate = %s, rejected_llm = %s, "
        "parse_errors = %s, llm_failopen = %s, cl_flagged_count = %s, "
        "hidden_rechecked_count = %s, image_hash_missing_count = %s, "
        "exonerated_count = %s, null_rates = %s, error = %s WHERE id = %s",
        (status, pages, new, delisted, rejected_rule, rejected_regate,
         rejected_llm, parse_errors,
         llm_failopen, cl_flagged_count, hidden_rechecked_count,
         image_hash_missing_count, exonerated_count,
         json.dumps(null_rates) if null_rates else None,
         error, run_id),
    )


def record_matview_refresh(conn: psycopg.Connection, run_id: int, ok: bool) -> None:
    """Record this run's post-commit matview-refresh outcome (pipeline.py's
    _try_refresh_matviews). A separate UPDATE, not a finish_run column: the
    refresh is attempted only after finish_run has already closed the row out
    on its own transaction."""
    conn.execute(
        "UPDATE scrape_runs SET matviews_refreshed = %s WHERE id = %s", (ok, run_id)
    )


def recent_statuses(conn: psycopg.Connection, through_run_id: int, limit: int) -> list[str]:
    """The most recent ``limit`` scrape_runs.status values up to and including
    ``through_run_id``, newest first. Used to detect a SUSTAINED (N-consecutive)
    degraded streak -- e.g. a revoked API key / expired claude CLI login
    silently reducing the scam gate to rules-only for hours -- as distinct
    from one transient fail-open cycle (tolerable; fail-open is by design)."""
    rows = conn.execute(
        "SELECT status FROM scrape_runs WHERE id <= %s ORDER BY id DESC LIMIT %s",
        (through_run_id, limit),
    ).fetchall()
    return [r[0] for r in rows]


def previous_null_rates(conn: psycopg.Connection, before_run_id: int) -> dict[str, float] | None:
    """Parser-drift baseline (review #26): the most recent completed run's
    per-field NULL rates before ``before_run_id``. None with no prior
    completed run, or one that recorded no rates (pre-migration history, or a
    cycle with no new listings to measure) -- callers fall back to an
    absolute-only drift check in that case."""
    row = conn.execute(
        "SELECT null_rates FROM scrape_runs "
        "WHERE id < %s AND finished_at IS NOT NULL "
        "ORDER BY id DESC LIMIT 1",
        (before_run_id,),
    ).fetchone()
    return row[0] if row and row[0] else None
