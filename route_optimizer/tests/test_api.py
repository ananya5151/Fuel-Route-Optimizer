"""Integration tests for the /api/route-optimize/ endpoint.

External calls (geocoding, routing, station load) are patched.
"""
from __future__ import annotations

from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from route_optimizer.services.optimizer import (
    FuelStop,
    OptimizationResult,
)
from route_optimizer.services.routing import Route
from route_optimizer.services.stations import Station, StationIndex


def _fake_route() -> Route:
    # A 600-mi straight-line polyline (3 vertices, ~300 mi each).
    return Route(
        distance_miles=600.0,
        duration_seconds=36000.0,
        geometry=[(32.78, -96.80), (35.28, -96.80), (37.78, -96.80)],
    )


def _fake_station(price: float) -> Station:
    return Station(
        truckstop_id=1,
        name="Test Station",
        address="I-44 EXIT 100",
        city="Testville",
        state="TX",
        lat=35.0,
        lng=-96.8,
        price=price,
    )


@override_settings(MAX_RANGE_MILES=500.0, MILES_PER_GALLON=10.0, TANK_CAPACITY_GALLONS=50.0)
class RouteOptimizeViewTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_400_on_missing_fields(self):
        resp = self.client.post("/api/route-optimize/", data={}, format="json")
        self.assertEqual(resp.status_code, 400)

    @patch("route_optimizer.views.geocode")
    @patch("route_optimizer.views.get_route")
    @patch("route_optimizer.views.get_station_index")
    @patch("route_optimizer.views.optimize_route")
    def test_happy_path(self, mock_opt, mock_index, mock_route, mock_geo):
        mock_geo.side_effect = [(32.78, -96.80), (37.78, -96.80)]  # Dallas-ish, KC-ish
        mock_route.return_value = _fake_route()
        mock_index.return_value = StationIndex([])
        mock_opt.return_value = OptimizationResult(
            fuel_stops=[
                FuelStop(
                    station=_fake_station(3.00),
                    along_miles=300.0,
                    gallons=20.0,
                    cost=60.0,
                )
            ],
            total_fuel_cost=60.0,
            total_gallons=20.0,
        )

        resp = self.client.post(
            "/api/route-optimize/",
            data={"start_location": "Dallas, TX", "end_location": "Kansas City, MO"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertIn("route", body)
        self.assertIn("fuel_stops", body)
        self.assertIn("total_fuel_cost", body)
        self.assertEqual(body["total_fuel_cost"], 60.0)
        self.assertEqual(body["route"]["distance_miles"], 600.0)
        self.assertEqual(len(body["route"]["geometry"]), 3)
        self.assertEqual(len(body["fuel_stops"]), 1)
        self.assertEqual(body["fuel_stops"][0]["price_per_gallon"], 3.00)

    @patch("route_optimizer.views.geocode")
    def test_404_on_bad_location(self, mock_geo):
        from route_optimizer.services.geocoding import GeocodeError
        mock_geo.side_effect = GeocodeError("Could not geocode location: 'Atlantis'")
        resp = self.client.post(
            "/api/route-optimize/",
            data={"start_location": "Atlantis", "end_location": "Chicago, IL"},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)
        self.assertIn("error", resp.json())

    @patch("route_optimizer.views.geocode")
    def test_400_when_outside_us(self, mock_geo):
        # London, UK
        mock_geo.side_effect = [(51.5074, -0.1278), (40.7128, -74.0060)]
        resp = self.client.post(
            "/api/route-optimize/",
            data={"start_location": "London, UK", "end_location": "NYC, NY"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("outside the USA", resp.json()["error"])

    @patch("route_optimizer.views.geocode")
    @patch("route_optimizer.views.get_route")
    def test_502_when_routing_fails(self, mock_route, mock_geo):
        from route_optimizer.services.routing import RoutingError
        mock_geo.side_effect = [(32.78, -96.80), (41.88, -87.63)]
        mock_route.side_effect = RoutingError("OSRM down, no fallback configured")
        resp = self.client.post(
            "/api/route-optimize/",
            data={"start_location": "Dallas, TX", "end_location": "Chicago, IL"},
            format="json",
        )
        self.assertEqual(resp.status_code, 502)
