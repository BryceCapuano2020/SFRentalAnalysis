"""Seed the neighborhoods table from the committed SF GeoJSON and resolve
listing coordinates to a neighborhood via PostGIS point-in-polygon."""
from __future__ import annotations

import json
from pathlib import Path

import psycopg

from ..config import settings

GEOJSON_PATH = Path(__file__).parent / "sf_neighborhoods.geojson"


def seed(conn: psycopg.Connection, subarea: str = "sfc") -> int:
    """Idempotently upsert official neighborhood polygons. Returns row count."""
    features = json.loads(GEOJSON_PATH.read_text())["features"]
    count = 0
    for feat in features:
        name = feat["properties"].get("nhood")
        geom = feat.get("geometry")
        if not name or not geom:
            continue
        conn.execute(
            "INSERT INTO neighborhoods (name, subarea, geom) "
            "VALUES (%s, %s, ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))) "
            "ON CONFLICT (subarea, name) DO UPDATE SET geom = EXCLUDED.geom",
            (name, subarea, json.dumps(geom)),
        )
        count += 1
    return count


def resolve(conn: psycopg.Connection, lat: float, lng: float,
            subarea: str = "sfc") -> int | None:
    """Return neighborhood id containing (lat, lng), or None (DESIGN step 6)."""
    row = conn.execute(
        "SELECT id FROM neighborhoods "
        "WHERE subarea = %s AND ST_Contains(geom, ST_SetSRID(ST_MakePoint(%s, %s), 4326)) "
        "LIMIT 1",
        (subarea, lng, lat),
    ).fetchone()
    return row[0] if row else None


def seed_cli() -> None:
    with psycopg.connect(settings.database_url) as conn:
        n = seed(conn)
        conn.commit()
        print(f"seeded {n} neighborhoods")


if __name__ == "__main__":
    seed_cli()
