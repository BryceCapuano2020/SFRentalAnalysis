"""Analytics endpoints under /api/stats."""
from __future__ import annotations

from typing import Literal

import psycopg
from fastapi import APIRouter, Depends, Query

from .. import queries as q
from ..deps import get_conn
from ..schemas import (
    ConcessionStatsResponse,

    BudgetResponse,
    GateAccuracyResponse,
    InventoryResponse,
    MarketResponse,
    NegotiationResponse,
    NeighborhoodStat,
    RentByBedsResponse,
    RepostsResponse,
    ScamRateResponse,
    ScamReasonsResponse,
    TrendsResponse,
    VelocityResponse,
)

router = APIRouter()

Window = Literal["30d", "90d", "180d", "365d"]

# Shared bounds for the hood/beds params repeated across these endpoints. beds
# is a RANGE (beds_min..beds_max, inclusive) over the 0..5 buckets where 5="5+"
# (open top); either bound omitted = unbounded on that side.
Hood = Query(None, ge=1, le=1_000_000)
BedsMin = Query(None, ge=0, le=5)
BedsMax = Query(None, ge=0, le=5)


@router.get("/trends", response_model=TrendsResponse)
def trends(hood: int | None = Hood, beds_min: int | None = BedsMin,
           beds_max: int | None = BedsMax,
           window: Window | None = None, conn: psycopg.Connection = Depends(get_conn)):
    return q.trends(conn, hood, beds_min, beds_max, q.since_of(window))


@router.get("/neighborhoods", response_model=list[NeighborhoodStat])
def neighborhood_stats(conn: psycopg.Connection = Depends(get_conn)):
    return q.neighborhood_stats(conn)


@router.get("/velocity", response_model=VelocityResponse)
def velocity(hood: int | None = Hood, beds_min: int | None = BedsMin,
             beds_max: int | None = BedsMax,
             window: Window | None = None, conn: psycopg.Connection = Depends(get_conn)):
    return q.velocity(conn, hood, beds_min, beds_max, q.since_of(window))


@router.get("/rent-by-beds", response_model=RentByBedsResponse)
def rent_by_beds(hood: int | None = Hood, window: Window | None = None,
                 conn: psycopg.Connection = Depends(get_conn)):
    return q.rent_by_beds(conn, hood, q.since_of(window))


@router.get("/inventory", response_model=InventoryResponse)
def inventory(hood: int | None = Hood, beds_min: int | None = BedsMin,
              beds_max: int | None = BedsMax,
              conn: psycopg.Connection = Depends(get_conn)):
    return q.inventory(conn, hood, beds_min, beds_max)


@router.get("/budget", response_model=BudgetResponse)
def budget(max_price: int = Query(..., gt=0, le=100_000_000),
           beds_min: int | None = BedsMin, beds_max: int | None = BedsMax,
           conn: psycopg.Connection = Depends(get_conn)):
    return q.budget(conn, max_price, beds_min, beds_max)


@router.get("/scam-rate", response_model=ScamRateResponse)
def scam_rate(window: Window | None = None,
              conn: psycopg.Connection = Depends(get_conn)):
    return q.scam_rate(conn, q.since_of(window))


@router.get("/scam-reasons", response_model=ScamReasonsResponse)
def scam_reasons(window: Window | None = None,
                  conn: psycopg.Connection = Depends(get_conn)):
    return q.scam_reasons(conn, q.since_of(window))


@router.get("/gate-accuracy", response_model=GateAccuracyResponse)
def gate_accuracy(days: int = Query(30, ge=1, le=365),
                   conn: psycopg.Connection = Depends(get_conn)):
    return q.gate_accuracy(conn, days)


@router.get("/reposts", response_model=RepostsResponse)
def reposts(window: Window | None = None,
            conn: psycopg.Connection = Depends(get_conn)):
    return q.reposts(conn, q.since_of(window))


@router.get("/concessions", response_model=ConcessionStatsResponse)
def concessions(conn: psycopg.Connection = Depends(get_conn)):
    return q.concession_stats(conn)


@router.get("/market", response_model=MarketResponse)
def market(conn: psycopg.Connection = Depends(get_conn)):
    return q.market(conn)


@router.get("/negotiation", response_model=NegotiationResponse)
def negotiation(hood: int | None = Hood, beds_min: int | None = BedsMin,
                beds_max: int | None = BedsMax,
                conn: psycopg.Connection = Depends(get_conn)):
    return q.negotiation(conn, hood, beds_min, beds_max)
