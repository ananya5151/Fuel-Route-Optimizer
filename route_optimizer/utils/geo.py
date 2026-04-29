"""Geometric utilities: haversine distance + projecting points onto a polyline.

All inputs/outputs are in (lat, lng) order, degrees. Distances are returned
in miles unless noted otherwise.
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np

EARTH_RADIUS_MILES = 3958.7613


def haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two (lat, lng) points in miles."""
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = rlat2 - rlat1
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(
        dlng / 2
    ) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def haversine_miles_vec(
    lat1: float, lng1: float, lats: np.ndarray, lngs: np.ndarray
) -> np.ndarray:
    """Vectorised haversine: distance from one point to N points."""
    rlat1 = math.radians(lat1)
    rlng1 = math.radians(lng1)
    rlats = np.radians(lats)
    rlngs = np.radians(lngs)
    dlat = rlats - rlat1
    dlng = rlngs - rlng1
    a = (
        np.sin(dlat / 2) ** 2
        + math.cos(rlat1) * np.cos(rlats) * np.sin(dlng / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


def cumulative_distances(coords: Sequence[tuple[float, float]]) -> list[float]:
    """Return [d0, d1, ..., dN] where d_i = miles travelled along the polyline
    from coords[0] to coords[i]. d0 is always 0.
    """
    out = [0.0]
    total = 0.0
    for i in range(1, len(coords)):
        lat1, lng1 = coords[i - 1]
        lat2, lng2 = coords[i]
        total += haversine_miles(lat1, lng1, lat2, lng2)
        out.append(total)
    return out


def project_point_onto_polyline(
    point: tuple[float, float],
    coords: Sequence[tuple[float, float]],
    cum_dists: Sequence[float],
) -> tuple[float, float]:
    """Find the closest point on a polyline to `point`.

    Returns:
        (perp_distance_miles, along_route_distance_miles)

    Uses an equirectangular approximation for projection (cheap, accurate
    enough at < 50-mile scales near the polyline). We compute haversine for
    the final perpendicular distance to keep that number honest.
    """
    if len(coords) < 2:
        # Degenerate polyline - just return distance to the single point.
        d = haversine_miles(point[0], point[1], coords[0][0], coords[0][1])
        return d, 0.0

    plat, plng = point
    # Equirectangular: scale lng by cos(latitude) so 1 unit ≈ 1 unit at this lat.
    cos_lat = math.cos(math.radians(plat))

    best_perp = float("inf")
    best_along = 0.0

    for i in range(len(coords) - 1):
        lat_a, lng_a = coords[i]
        lat_b, lng_b = coords[i + 1]

        ax = (lng_a - plng) * cos_lat
        ay = lat_a - plat
        bx = (lng_b - plng) * cos_lat
        by = lat_b - plat

        # Vector from A to B
        dx = bx - ax
        dy = by - ay
        seg_len_sq = dx * dx + dy * dy
        if seg_len_sq < 1e-12:
            # Zero-length segment, skip
            continue

        # Param t of projection of P (origin) onto AB
        t = -(ax * dx + ay * dy) / seg_len_sq
        t = max(0.0, min(1.0, t))

        # Closest point on segment, in the same equirect frame
        cx = ax + t * dx
        cy = ay + t * dy
        # Closest point in lat/lng:
        c_lat = plat + cy
        c_lng = plng + cx / cos_lat if cos_lat else plng

        perp = haversine_miles(plat, plng, c_lat, c_lng)
        if perp < best_perp:
            best_perp = perp
            seg_start_dist = cum_dists[i]
            seg_end_dist = cum_dists[i + 1]
            best_along = seg_start_dist + t * (seg_end_dist - seg_start_dist)

    return best_perp, best_along


def point_at_distance_along(
    coords: Sequence[tuple[float, float]],
    cum_dists: Sequence[float],
    target_miles: float,
) -> tuple[float, float]:
    """Return the (lat, lng) at a given distance along the polyline.

    Clamps to endpoints if target is out of range.
    """
    if target_miles <= 0:
        return coords[0]
    if target_miles >= cum_dists[-1]:
        return coords[-1]
    # Binary search would be cleaner; linear scan is fine for our polyline sizes.
    for i in range(1, len(cum_dists)):
        if cum_dists[i] >= target_miles:
            d_a = cum_dists[i - 1]
            d_b = cum_dists[i]
            if d_b == d_a:
                return coords[i]
            t = (target_miles - d_a) / (d_b - d_a)
            lat = coords[i - 1][0] + t * (coords[i][0] - coords[i - 1][0])
            lng = coords[i - 1][1] + t * (coords[i][1] - coords[i - 1][1])
            return lat, lng
    return coords[-1]


def in_us_bbox(lat: float, lng: float) -> bool:
    """Loose check: is (lat, lng) inside the bounding box of the contiguous US,
    Alaska, or Hawaii? Used for input validation, not precise geometry.
    """
    # Contiguous US
    if 24.5 <= lat <= 49.5 and -125.0 <= lng <= -66.5:
        return True
    # Alaska
    if 51.0 <= lat <= 71.5 and -180.0 <= lng <= -129.0:
        return True
    # Hawaii
    if 18.5 <= lat <= 22.5 and -161.0 <= lng <= -154.5:
        return True
    return False
