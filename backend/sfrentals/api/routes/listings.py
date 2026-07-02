"""Paginated clean-listing browser under /api/listings."""
from __future__ import annotations

from typing import Literal

import psycopg
from fastapi import APIRouter, Depends, Query

from .. import queries as q
from ..deps import get_conn
from ..schemas import GeoListing, ListingsResponse

router = APIRouter()


@router.get("/listings/geo", response_model=list[GeoListing])
def listings_geo(
    beds: int | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
    conn: psycopg.Connection = Depends(get_conn),
):
    return q.listings_geo(conn, beds=beds, min_price=min_price, max_price=max_price)

Sort = Literal[
    "price", "-price", "beds", "-beds", "sqft", "-sqft",
    "posted", "-posted", "dom", "-dom", "vs_market", "-vs_market",
    "price_cut", "-price_cut",
]


@router.get("/listings", response_model=ListingsResponse)
def listings(
    hood: int | None = None,
    beds: int | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
    min_sqft: int | None = None,
    active: bool | None = None,
    has_concession: bool | None = None,
    has_price_cut: bool | None = None,
    value: Literal["good"] | None = None,
    first_seen_hours: int | None = Query(None, gt=0),
    min_dom: int | None = Query(None, ge=1),
    reposted: bool | None = None,
    sort: Sort | None = None,
    page: int = Query(1, ge=1),
    conn: psycopg.Connection = Depends(get_conn),
):
    return q.listings(
        conn, hood=hood, beds=beds, min_price=min_price, max_price=max_price,
        min_sqft=min_sqft, active=active, has_concession=has_concession,
        has_price_cut=has_price_cut, value=value,
        first_seen_hours=first_seen_hours, min_dom=min_dom, reposted=reposted,
        sort=sort, page=page,
    )
