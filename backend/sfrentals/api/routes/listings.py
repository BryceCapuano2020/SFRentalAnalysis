"""Paginated clean-listing browser under /api/listings."""
from __future__ import annotations

from typing import Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query

from .. import queries as q
from ..deps import get_conn
from ..schemas import GeoListing, ListingDetailResponse, ListingsResponse

router = APIRouter()


@router.get("/listings/geo", response_model=list[GeoListing])
def listings_geo(
    beds_min: int | None = Query(None, ge=0, le=5),
    beds_max: int | None = Query(None, ge=0, le=5),
    min_price: int | None = Query(None, ge=0, le=100_000_000),
    max_price: int | None = Query(None, ge=0, le=100_000_000),
    conn: psycopg.Connection = Depends(get_conn),
):
    return q.listings_geo(conn, beds_min=beds_min, beds_max=beds_max,
                          min_price=min_price, max_price=max_price)

Sort = Literal[
    "price", "-price", "beds", "-beds", "sqft", "-sqft",
    "posted", "-posted", "dom", "-dom", "vs_market", "-vs_market",
    "price_cut", "-price_cut",
]

HousingType = Literal[
    "apartment", "condo", "house", "townhouse", "duplex", "loft", "flat", "other",
]


@router.get("/listings", response_model=ListingsResponse)
def listings(
    hood: int | None = Query(None, ge=1, le=1_000_000),
    beds_min: int | None = Query(None, ge=0, le=5),
    beds_max: int | None = Query(None, ge=0, le=5),
    min_price: int | None = Query(None, ge=0, le=100_000_000),
    max_price: int | None = Query(None, ge=0, le=100_000_000),
    min_sqft: int | None = Query(None, ge=0, le=1_000_000),
    has_concession: bool | None = None,
    has_price_cut: bool | None = None,
    first_seen_hours: int | None = Query(None, gt=0, le=1_000_000),
    min_dom: int | None = Query(None, ge=1, le=100_000),
    reposted: bool | None = None,
    pets: Literal["cat", "dog", "any"] | None = None,
    laundry_in_unit: bool | None = None,
    parking: bool | None = None,
    housing_type: HousingType | None = None,
    status: Literal["active", "delisted", "all"] = "active",
    sort: Sort | None = None,
    # Capped well below int4 range: a deep OFFSET forces a full sort+discard
    # over the whole filtered set, so bound it far short of any legitimate use
    # (25/page * 1000 = 25k rows deep) rather than let it reach the DB unbounded.
    page: int = Query(1, ge=1, le=1_000),
    conn: psycopg.Connection = Depends(get_conn),
):
    """Paginated listing browser. `status` is the single visibility knob and
    defaults to "active" (default-deny): only live rows unless the caller opts
    into "delisted" (archive) or "all" (both)."""
    return q.listings(
        conn, hood=hood, beds_min=beds_min, beds_max=beds_max,
        min_price=min_price, max_price=max_price,
        min_sqft=min_sqft, has_concession=has_concession,
        has_price_cut=has_price_cut,
        first_seen_hours=first_seen_hours, min_dom=min_dom, reposted=reposted,
        pets=pets, laundry_in_unit=laundry_in_unit, parking=parking,
        housing_type=housing_type, status=status,
        sort=sort, page=page,
    )


# Declared after the static /listings and /listings/geo routes so the int path
# param can't shadow them. Serves both active and delisted (archive) listings.
@router.get("/listings/{cl_post_id}", response_model=ListingDetailResponse)
def listing_detail(
    cl_post_id: int,
    conn: psycopg.Connection = Depends(get_conn),
):
    detail = q.listing_detail(conn, cl_post_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="listing not found")
    return detail
