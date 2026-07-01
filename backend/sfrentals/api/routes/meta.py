"""Freshness/health + dropdown source under /api/meta."""
from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends, HTTPException

from .. import queries as q
from ..deps import get_conn
from ..schemas import LastRun, Neighborhood

router = APIRouter()


@router.get("/last-run", response_model=LastRun)
def last_run(conn: psycopg.Connection = Depends(get_conn)):
    run = q.last_run(conn)
    if run is None:
        raise HTTPException(status_code=404, detail="no scrape runs yet")
    return run


@router.get("/neighborhoods", response_model=list[Neighborhood])
def neighborhoods(conn: psycopg.Connection = Depends(get_conn)):
    return q.neighborhoods(conn)
