"""HTTP endpoint: POST /api/route-optimize/."""
from __future__ import annotations

import logging

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import RouteOptimizeRequestSerializer
from .services.geocoding import GeocodeError, geocode
from .services.optimizer import OptimizationError, optimize_route
from .services.routing import RoutingError, get_route
from .services.stations import get_station_index
from .utils.geo import in_us_bbox

log = logging.getLogger(__name__)


def _error(message: str, http_status: int, **extra) -> Response:
    payload = {"error": message, **extra}
    return Response(payload, status=http_status)


class RouteOptimizeView(APIView):
    """Compute the cheapest fueling plan for a US driving route.

    Request body:
        {
          "start_location": "Dallas, TX",
          "end_location":   "Chicago, IL"
        }

    Response 200:
        {
          "route": {"distance_miles": ..., "geometry": [[lat,lng], ...]},
          "fuel_stops": [...],
          "total_fuel_cost": ...
        }
    """

    def post(self, request, *args, **kwargs):
        serializer = RouteOptimizeRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return _error(
                "Invalid request body",
                status.HTTP_400_BAD_REQUEST,
                detail=serializer.errors,
            )
        start_text = serializer.validated_data["start_location"]
        end_text = serializer.validated_data["end_location"]

        # 1) Geocode
        try:
            start = geocode(start_text)
            end = geocode(end_text)
        except GeocodeError as exc:
            return _error(str(exc), status.HTTP_404_NOT_FOUND)

        # 2) US bbox sanity check
        if not in_us_bbox(*start):
            return _error(
                f"start_location is outside the USA: {start_text!r}",
                status.HTTP_400_BAD_REQUEST,
            )
        if not in_us_bbox(*end):
            return _error(
                f"end_location is outside the USA: {end_text!r}",
                status.HTTP_400_BAD_REQUEST,
            )

        # 3) Driving route
        try:
            route = get_route(start, end)
        except RoutingError as exc:
            log.exception("Routing failure")
            return _error(str(exc), status.HTTP_502_BAD_GATEWAY)

        # 4) Fuel optimisation
        try:
            index = get_station_index()
        except FileNotFoundError as exc:
            log.exception("Station data missing")
            return _error(
                "Server fuel-station data is not available.",
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            )

        try:
            plan = optimize_route(route.geometry, route.distance_miles, index)
        except OptimizationError as exc:
            return _error(
                "Could not build a feasible fueling plan for this route.",
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            )

        body = {
            "route": {
                "distance_miles": round(route.distance_miles, 2),
                "duration_seconds": round(route.duration_seconds, 0),
                "start": {"lat": start[0], "lng": start[1], "query": start_text},
                "end": {"lat": end[0], "lng": end[1], "query": end_text},
                "geometry": [[lat, lng] for lat, lng in route.geometry],
            },
            "fuel_stops": [s.to_dict() for s in plan.fuel_stops],
            "total_fuel_cost": round(plan.total_fuel_cost, 2),
            "total_gallons_purchased": round(plan.total_gallons, 3),
        }
        return Response(body, status=status.HTTP_200_OK)
