"""Fuel-stop optimisation along a driving route.

Algorithm: classic gas-station greedy with look-ahead.

  At any station we currently have access to, we ask:
    "Within my remaining range, is there a station with a strictly lower
     price than the cheapest reachable station?"

    - If a *cheaper* station is reachable, buy *only enough* to reach it.
    - Otherwise, fill the tank (capped) here, because nothing cheaper is in
      reach and we want to push the deepest into the route on this cheap fuel.

  Special case: if the destination is reachable on current fuel, we are done.

This rule is provably optimal for the 1-D fuel problem with a tank cap,
constant mpg, and no detours — see e.g. Lin et al., "How to optimally
fill up your tank", 2007 (ACM SIGACT). It runs in O(N log N) on the
ordered station list (we use a sorted list + linear scan over the look-
ahead window, which is fine for N ~ a few hundred).

We start with a full tank (free starter fuel) — this matches typical user
intent ("I'm at home, I'll fill up before I leave"). The first station
is the first *useful* refuel along the way.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Sequence

from django.conf import settings

from ..utils.geo import (
    cumulative_distances,
    project_point_onto_polyline,
)
from .stations import Station, StationIndex

log = logging.getLogger(__name__)


@dataclass
class CandidateStation:
    """A station that's near the route, with its along-route position."""

    station: Station
    along_miles: float  # distance from start along the route polyline
    perp_miles: float   # perpendicular distance from polyline


@dataclass
class FuelStop:
    station: Station
    along_miles: float
    gallons: float
    cost: float

    def to_dict(self) -> dict:
        return {
            "name": self.station.name,
            "address": self.station.address,
            "city": self.station.city,
            "state": self.station.state,
            "lat": self.station.lat,
            "lng": self.station.lng,
            "price_per_gallon": round(self.station.price, 4),
            "gallons_filled": round(self.gallons, 3),
            "cost": round(self.cost, 2),
            "miles_into_route": round(self.along_miles, 1),
        }


@dataclass
class OptimizationResult:
    fuel_stops: list[FuelStop]
    total_fuel_cost: float
    total_gallons: float

    def to_dict(self) -> dict:
        return {
            "fuel_stops": [s.to_dict() for s in self.fuel_stops],
            "total_fuel_cost": round(self.total_fuel_cost, 2),
            "total_gallons_purchased": round(self.total_gallons, 3),
        }


class OptimizationError(Exception):
    """Raised when no feasible fueling plan exists for the route."""


# --- Step 1: snap stations to the route ---


def find_candidates(
    geometry: Sequence[tuple[float, float]],
    index: StationIndex,
    snap_radius_miles: float,
) -> list[CandidateStation]:
    """Find all stations within snap_radius_miles of the route polyline.

    Returns them sorted by along-route distance.
    """
    if not geometry or index.tree is None:
        return []

    cum = cumulative_distances(geometry)

    # Pre-prune: collect station indices near *any* polyline vertex.
    # Generous radius (snap + 1 mi) to catch stations between vertices too.
    # Sample every ~25 mi to keep the candidate set tractable on long routes.
    seen: set[int] = set()
    sample_step_miles = 25.0
    sample_indices = [0]
    next_target = sample_step_miles
    for i, d in enumerate(cum):
        if d >= next_target:
            sample_indices.append(i)
            next_target += sample_step_miles
    if sample_indices[-1] != len(cum) - 1:
        sample_indices.append(len(cum) - 1)

    for i in sample_indices:
        lat, lng = geometry[i]
        # Pad so a station roughly between two samples isn't missed.
        for idx in index.query_radius(lat, lng, snap_radius_miles + sample_step_miles):
            seen.add(idx)

    # Now do the precise projection onto the polyline for each candidate.
    candidates: list[CandidateStation] = []
    for idx in seen:
        st = index.stations[idx]
        perp, along = project_point_onto_polyline(
            (st.lat, st.lng), geometry, cum
        )
        if perp <= snap_radius_miles:
            candidates.append(
                CandidateStation(station=st, along_miles=along, perp_miles=perp)
            )

    candidates.sort(key=lambda c: c.along_miles)
    return candidates


# --- Step 2: greedy fueling with look-ahead ---


def plan_fueling(
    candidates: Sequence[CandidateStation],
    total_route_miles: float,
    *,
    max_range_miles: float,
    miles_per_gallon: float,
    tank_capacity: float,
) -> OptimizationResult:
    """Run the greedy fueling algorithm.

    Assumes we start with a full tank (no first-fill cost), which is the
    natural model: the user fuels up at home before leaving.
    """
    stops: list[FuelStop] = []

    # Defensive: dedupe candidates that snap to (essentially) the same point.
    # If two stations are within 0.05 mi of each other on the route, keep only
    # the cheaper one — it dominates.
    dedup: list[CandidateStation] = []
    for c in candidates:
        if dedup and abs(dedup[-1].along_miles - c.along_miles) < 0.05:
            if c.station.price < dedup[-1].station.price:
                dedup[-1] = c
            continue
        dedup.append(c)
    candidates = dedup

    fuel_gallons = tank_capacity  # start full
    pos_miles = 0.0

    if total_route_miles <= 0:
        return OptimizationResult(fuel_stops=[], total_fuel_cost=0.0, total_gallons=0.0)

    # Quick win: if we can reach the destination on a full tank, no stops needed.
    if total_route_miles <= max_range_miles:
        return OptimizationResult(fuel_stops=[], total_fuel_cost=0.0, total_gallons=0.0)

    if not candidates:
        raise OptimizationError(
            "Route exceeds vehicle range and no fuel stations were found "
            "within the snap radius."
        )

    # Walk station-by-station in order. At each station we can reach, decide
    # whether to buy here and how much.
    i = 0
    n = len(candidates)
    while True:
        # Check if destination is reachable from current position.
        miles_to_dest = total_route_miles - pos_miles
        range_left = fuel_gallons * miles_per_gallon
        if miles_to_dest <= range_left:
            break  # Done.

        # Find the next station(s) reachable from current position. The
        # algorithm operates "at" a station — we move to the first reachable
        # station, decide there, then advance.
        # If no station is reachable from here, we are stranded.
        # First, make sure i points at the next station ahead of us.
        while i < n and candidates[i].along_miles <= pos_miles + 1e-6:
            i += 1
        if i >= n:
            # No stations between here and destination, but destination is
            # out of range. Stranded.
            raise OptimizationError(
                f"No fuel stations between mile {pos_miles:.1f} and "
                f"destination at mile {total_route_miles:.1f} (route "
                f"exceeds vehicle range)."
            )

        # Travel to the next station.
        next_st = candidates[i]
        travel_miles = next_st.along_miles - pos_miles
        if travel_miles > range_left + 1e-6:
            # Even the next station is out of reach — fail loudly.
            raise OptimizationError(
                f"Station at mile {next_st.along_miles:.1f} is out of range "
                f"({travel_miles:.1f} mi away, only {range_left:.1f} mi of "
                f"fuel remaining at mile {pos_miles:.1f})."
            )
        fuel_gallons -= travel_miles / miles_per_gallon
        pos_miles = next_st.along_miles

        # Now decide: buy here, and if so, how much?
        cur_price = next_st.station.price

        # Look-ahead: among stations reachable on a full tank from here, is
        # there one strictly cheaper?
        reach_limit = pos_miles + max_range_miles
        cheaper_target: CandidateStation | None = None
        # cheapest_reachable: best (lowest) price among reachable stations
        for j in range(i + 1, n):
            cand = candidates[j]
            if cand.along_miles > reach_limit + 1e-6:
                break
            if cand.station.price < cur_price:
                cheaper_target = cand
                break  # the *first* cheaper station in reach is what we aim for

        # Decide on fill quantity:
        if cheaper_target is not None:
            # Buy just enough to reach the cheaper station.
            miles_needed = cheaper_target.along_miles - pos_miles
            gallons_needed = miles_needed / miles_per_gallon
            buy = max(0.0, gallons_needed - fuel_gallons)
            # Bound by tank capacity.
            buy = min(buy, tank_capacity - fuel_gallons)
        else:
            # Nothing cheaper in reach — fill up to the tank cap.
            buy = tank_capacity - fuel_gallons
            # But don't buy more than needed to reach the destination.
            miles_needed = total_route_miles - pos_miles
            gallons_to_dest = miles_needed / miles_per_gallon
            buy = min(buy, max(0.0, gallons_to_dest - fuel_gallons))

        if buy > 1e-6:
            cost = buy * cur_price
            stops.append(
                FuelStop(
                    station=next_st.station,
                    along_miles=pos_miles,
                    gallons=buy,
                    cost=cost,
                )
            )
            fuel_gallons += buy

        i += 1  # Advance past the station we just considered.

        # Safety: if we made no progress and have no fuel, bail.
        if fuel_gallons * miles_per_gallon < 1e-3 and pos_miles < total_route_miles:
            raise OptimizationError(
                f"Stranded at mile {pos_miles:.1f} with no fuel and no "
                f"reachable cheaper station."
            )

    total_cost = sum(s.cost for s in stops)
    total_gallons = sum(s.gallons for s in stops)
    return OptimizationResult(
        fuel_stops=stops, total_fuel_cost=total_cost, total_gallons=total_gallons
    )


# --- Convenience wrapper used by the view ---


def optimize_route(
    geometry: Sequence[tuple[float, float]],
    total_route_miles: float,
    index: StationIndex,
) -> OptimizationResult:
    candidates = find_candidates(
        geometry, index, snap_radius_miles=settings.SNAP_RADIUS_MILES
    )
    log.info(
        "Found %d candidate stations within %.1f mi of route",
        len(candidates),
        settings.SNAP_RADIUS_MILES,
    )
    return plan_fueling(
        candidates,
        total_route_miles,
        max_range_miles=settings.MAX_RANGE_MILES,
        miles_per_gallon=settings.MILES_PER_GALLON,
        tank_capacity=settings.TANK_CAPACITY_GALLONS,
    )
