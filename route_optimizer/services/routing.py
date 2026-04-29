"""Driving-route service. OSRM primary, OpenRouteService fallback.

Both providers return a list of (lat, lng) coordinates and a total
distance in meters; we normalise to a common shape and convert to miles.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import requests
from django.conf import settings

from ..utils.cache import memoize

log = logging.getLogger(__name__)


METERS_PER_MILE = 1609.344


class RoutingError(Exception):
    """Raised when no driving route could be obtained from any provider."""


@dataclass
class Route:
    distance_miles: float
    duration_seconds: float
    geometry: list[tuple[float, float]]  # ordered (lat, lng) coordinates

    def to_dict(self) -> dict:
        return {
            "distance_miles": round(self.distance_miles, 2),
            "duration_seconds": round(self.duration_seconds, 0),
            "geometry": [[lat, lng] for lat, lng in self.geometry],
        }


def _round_coord(c: tuple[float, float]) -> tuple[float, float]:
    """Round to 4 decimals (~11m) for cache key stability."""
    return round(c[0], 4), round(c[1], 4)


def _osrm_route(
    start: tuple[float, float], end: tuple[float, float]
) -> Route | None:
    s_lat, s_lng = start
    e_lat, e_lng = end
    url = (
        f"{settings.OSRM_URL.rstrip('/')}/route/v1/driving/"
        f"{s_lng},{s_lat};{e_lng},{e_lat}"
    )
    params = {"overview": "full", "geometries": "geojson", "steps": "false"}
    try:
        resp = requests.get(url, params=params, timeout=settings.HTTP_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.warning("OSRM request failed: %s", exc)
        return None
    data = resp.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        log.warning("OSRM returned no route: %s", data.get("code"))
        return None
    route = data["routes"][0]
    coords = route["geometry"]["coordinates"]  # GeoJSON: [lng, lat]
    geometry = [(lat, lng) for lng, lat in coords]
    return Route(
        distance_miles=route["distance"] / METERS_PER_MILE,
        duration_seconds=route["duration"],
        geometry=geometry,
    )


def _ors_route(
    start: tuple[float, float], end: tuple[float, float]
) -> Route | None:
    api_key = settings.ORS_API_KEY
    if not api_key:
        log.info("ORS_API_KEY not configured; skipping ORS fallback.")
        return None

    url = (
        f"{settings.ORS_URL.rstrip('/')}/v2/directions/driving-car/geojson"
    )
    headers = {
        "Authorization": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    body = {
        "coordinates": [
            [start[1], start[0]],  # ORS wants lng, lat
            [end[1], end[0]],
        ]
    }
    try:
        resp = requests.post(
            url, json=body, headers=headers, timeout=settings.HTTP_TIMEOUT
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.warning("ORS request failed: %s", exc)
        return None
    data = resp.json()
    feats = data.get("features") or []
    if not feats:
        return None
    feat = feats[0]
    summary = feat.get("properties", {}).get("summary", {})
    coords = feat.get("geometry", {}).get("coordinates", [])
    if not coords:
        return None
    geometry = [(lat, lng) for lng, lat in coords]
    return Route(
        distance_miles=summary.get("distance", 0.0) / METERS_PER_MILE,
        duration_seconds=summary.get("duration", 0.0),
        geometry=geometry,
    )


@memoize("route", ttl=3600)
def get_route(start: tuple[float, float], end: tuple[float, float]) -> Route:
    """Get a driving route from start to end. Cached for 1 hour.

    Tries OSRM first, then ORS. Raises RoutingError if both fail.
    """
    s = _round_coord(start)
    e = _round_coord(end)

    route = _osrm_route(s, e)
    if route is not None:
        return route

    log.info("Falling back to OpenRouteService.")
    route = _ors_route(s, e)
    if route is not None:
        return route

    raise RoutingError(
        "No driving route could be obtained from OSRM or OpenRouteService."
    )
