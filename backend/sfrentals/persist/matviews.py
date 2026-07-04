"""Materialized-view refresh (DESIGN §4 step 9)."""
from __future__ import annotations

import psycopg


def refresh_matviews(conn: psycopg.Connection) -> None:
    for mv in ("mv_price_trends", "mv_neighborhood_stats", "mv_delist_norms"):
        try:
            conn.execute(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {mv}")
        except psycopg.errors.ObjectNotInPrerequisiteState:
            # CONCURRENTLY needs a prior populated state; fall back on first run.
            conn.rollback()
            conn.execute(f"REFRESH MATERIALIZED VIEW {mv}")
