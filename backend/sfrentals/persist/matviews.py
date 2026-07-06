"""Materialized-view refresh (DESIGN §4 step 9)."""
from __future__ import annotations

import psycopg


def refresh_matviews(conn: psycopg.Connection) -> None:
    try:
        conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_neighborhood_stats")
    except psycopg.errors.ObjectNotInPrerequisiteState:
        # CONCURRENTLY needs a prior populated state; fall back on first run.
        conn.rollback()
        conn.execute("REFRESH MATERIALIZED VIEW mv_neighborhood_stats")
