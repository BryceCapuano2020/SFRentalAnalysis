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
    DistributionResponse,
    GateAccuracyResponse,
    InventoryResponse,
    MarketResponse,
    NegotiationResponse,
    NeighborhoodStat,
    PriceCutsResponse,
    ScamRateResponse,
    ScamReasonsResponse,
    TrendsResponse,
    VelocityResponse,
)

router = APIRouter()

Window = Literal["30d", "90d", "180d", "365d"]

# Shared bounds for the hood/beds pair repeated across these endpoints.
Hood = Query(None, ge=1, le=1_000_000)
Beds = Query(None, ge=0, le=100)


@router.get("/trends", response_model=TrendsResponse)
def trends(hood: int | None = Hood, beds: int | None = Beds,
           window: Window | None = None, conn: psycopg.Connection = Depends(get_conn)):
    return q.trends(conn, hood, beds, q.since_of(window))


@router.get("/neighborhoods", response_model=list[NeighborhoodStat])
def neighborhood_stats(conn: psycopg.Connection = Depends(get_conn)):
    return q.neighborhood_stats(conn)


@router.get("/velocity", response_model=VelocityResponse)
def velocity(hood: int | None = Hood, beds: int | None = Beds,
             window: Window | None = None, conn: psycopg.Connection = Depends(get_conn)):
    return q.velocity(conn, hood, beds, q.since_of(window))


@router.get("/distribution", response_model=DistributionResponse)
def distribution(hood: int | None = Hood, beds: int | None = Beds,
                 window: Window | None = None,
                 conn: psycopg.Connection = Depends(get_conn)):
    return q.distribution(conn, hood, beds, q.since_of(window))


@router.get("/inventory", response_model=InventoryResponse)
def inventory(hood: int | None = Hood, beds: int | None = Beds,
              conn: psycopg.Connection = Depends(get_conn)):
    return q.inventory(conn, hood, beds)


@router.get("/budget", response_model=BudgetResponse)
def budget(max_price: int = Query(..., gt=0, le=100_000_000), beds: int | None = Beds,
           conn: psycopg.Connection = Depends(get_conn)):
    return q.budget(conn, max_price, beds)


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


@router.get("/price-cuts", response_model=PriceCutsResponse)
def price_cuts(window: Window | None = None,
               conn: psycopg.Connection = Depends(get_conn)):
    return q.price_cuts(conn, q.since_of(window))


@router.get("/concessions", response_model=ConcessionStatsResponse)
def concessions(conn: psycopg.Connection = Depends(get_conn)):
    return q.concession_stats(conn)


@router.get("/market", response_model=MarketResponse)
def market(conn: psycopg.Connection = Depends(get_conn)):
    return q.market(conn)


@router.get("/negotiation", response_model=NegotiationResponse)
def negotiation(hood: int | None = Hood, beds: int | None = Beds,
                conn: psycopg.Connection = Depends(get_conn)):
    return q.negotiation(conn, hood, beds)
