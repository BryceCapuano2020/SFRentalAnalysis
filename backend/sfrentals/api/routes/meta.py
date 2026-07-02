"""Freshness/health + dropdown source under /api/meta."""
from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends

from .. import queries as q
from ..deps import get_conn
from ..schemas import LastRun, Neighborhood

router = APIRouter()


@router.get("/last-run", response_model=LastRun | None)
def last_run(conn: psycopg.Connection = Depends(get_conn)):
    # 200 null (not 404) before the first scrape: "no runs yet" is a normal
    # empty state, letting the UI render a graceful header without error noise.
    return q.last_run(conn)


@router.get("/neighborhoods", response_model=list[Neighborhood])
def neighborhoods(conn: psycopg.Connection = Depends(get_conn)):
    return q.neighborhoods(conn)


@router.get("/neighborhoods.geojson")
def neighborhoods_geojson(conn: psycopg.Connection = Depends(get_conn)) -> dict:
    # Raw GeoJSON FeatureCollection (loose dict, not a pydantic model) — feeds
    # the map choropleth directly as a MapLibre geojson source.
    return q.neighborhoods_geojson(conn)
