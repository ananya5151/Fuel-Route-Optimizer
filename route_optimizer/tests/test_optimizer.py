"""Tests for the fuel-stop optimizer.

We construct synthetic routes (a long straight line) and synthetic
stations with known prices to verify the algorithm picks the cheapest
feasible plan.
"""
from __future__ import annotations

from django.test import TestCase

from route_optimizer.services.optimizer import (
    CandidateStation,
    OptimizationError,
    plan_fueling,
)
from route_optimizer.services.stations import Station


def _mk_station(tid: int, name: str, price: float) -> Station:
    return Station(
        truckstop_id=tid,
        name=name,
        address="",
        city="",
        state="XX",
        lat=0.0,
        lng=0.0,
        price=price,
    )


def _candidate(tid: int, price: float, along: float) -> CandidateStation:
    return CandidateStation(
        station=_mk_station(tid, f"S{tid}", price),
        along_miles=along,
        perp_miles=0.0,
    )


# Standard vehicle constants for these tests
RANGE = 500.0
MPG = 10.0
TANK = 50.0


class ShortRouteTests(TestCase):
    def test_no_stops_when_route_within_range(self):
        result = plan_fueling(
            candidates=[],
            total_route_miles=400.0,
            max_range_miles=RANGE,
            miles_per_gallon=MPG,
            tank_capacity=TANK,
        )
        self.assertEqual(result.fuel_stops, [])
        self.assertEqual(result.total_fuel_cost, 0.0)


class LongRouteNoStationsTests(TestCase):
    def test_error_when_no_stations(self):
        with self.assertRaises(OptimizationError):
            plan_fueling(
                candidates=[],
                total_route_miles=800.0,
                max_range_miles=RANGE,
                miles_per_gallon=MPG,
                tank_capacity=TANK,
            )


class CheapestStationPickedTests(TestCase):
    def test_picks_cheapest_within_reach(self):
        """Route is 800 mi. Three stations near mile 400, all reachable.
        We should pick the cheapest one (station C at $2.00)."""
        cands = [
            _candidate(1, 3.50, 380),
            _candidate(2, 3.20, 400),
            _candidate(3, 2.00, 420),
        ]
        result = plan_fueling(
            candidates=cands,
            total_route_miles=800.0,
            max_range_miles=RANGE,
            miles_per_gallon=MPG,
            tank_capacity=TANK,
        )
        # Exactly one stop, at the cheapest station.
        self.assertEqual(len(result.fuel_stops), 1)
        self.assertEqual(result.fuel_stops[0].station.truckstop_id, 3)
        # Started with full 50 gal -> used 42 gal to reach mile 420 -> 8 gal left.
        # Remaining trip = 380 mi = 38 gal needed. Buy 38 - 8 = 30 gal at $2.00.
        self.assertAlmostEqual(result.fuel_stops[0].gallons, 30.0, places=3)
        self.assertAlmostEqual(result.total_fuel_cost, 30.0 * 2.00, places=2)


class LookAheadCheaperTests(TestCase):
    def test_buy_minimum_when_cheaper_ahead(self):
        """First reachable station is $4. A cheaper $2 station is 100 mi ahead.
        Optimizer should buy *only enough at $4 to reach $2*, then fill up at $2.

        Route: 900 mi. We start with full tank (500 mi range).
          - Mile 100: $4.00 station
          - Mile 200: $2.00 station
        At mile 100, we have 40 gal left (used 10). Cheaper at mile 200, only
        100 mi away (10 gal needed). We have 40 — no purchase needed.
        At mile 200, we have 30 gal left, no cheaper ahead, fill to 50 = buy 20.
        That gets us 500 more miles (mile 700). Then mile 700 has nothing,
        so it should fail OR we should plant another station.
        Plant: $3 at mile 700 to make it feasible.
        """
        cands = [
            _candidate(1, 4.00, 100),
            _candidate(2, 2.00, 200),
            _candidate(3, 3.00, 700),
        ]
        result = plan_fueling(
            candidates=cands,
            total_route_miles=900.0,
            max_range_miles=RANGE,
            miles_per_gallon=MPG,
            tank_capacity=TANK,
        )
        # We should NOT buy at the $4 station
        bought_ids = [s.station.truckstop_id for s in result.fuel_stops]
        self.assertNotIn(1, bought_ids)
        # We should buy at $2 (id=2) and $3 (id=3)
        self.assertIn(2, bought_ids)
        self.assertIn(3, bought_ids)


class FillUpWhenNoCheaperAheadTests(TestCase):
    def test_fills_tank_when_nothing_cheaper(self):
        """Single station at $3 at mile 100. Route 600 mi.
        At mile 100, nothing cheaper ahead -> fill to tank cap.
        We need to reach mile 600 = 500 mi remaining = 50 gal needed.
        Tank holds 50 gal. We have 40 left when we get there. Buy 10.
        """
        cands = [_candidate(1, 3.00, 100)]
        result = plan_fueling(
            candidates=cands,
            total_route_miles=600.0,
            max_range_miles=RANGE,
            miles_per_gallon=MPG,
            tank_capacity=TANK,
        )
        self.assertEqual(len(result.fuel_stops), 1)
        # Buy enough to cover the remaining 500 miles from the station,
        # accounting for the 40 gal already in tank.
        self.assertAlmostEqual(result.fuel_stops[0].gallons, 10.0, places=2)


class StrandedTests(TestCase):
    def test_stranded_if_gap_too_large(self):
        """Stations bunched at the start, then a 600-mi gap to destination."""
        cands = [
            _candidate(1, 3.00, 50),
            _candidate(2, 3.00, 100),
        ]
        with self.assertRaises(OptimizationError):
            plan_fueling(
                candidates=cands,
                total_route_miles=900.0,  # 800 mi from last station, > 500
                max_range_miles=RANGE,
                miles_per_gallon=MPG,
                tank_capacity=TANK,
            )


class TotalCostMatchesSumTests(TestCase):
    def test_total_cost_invariant(self):
        cands = [
            _candidate(1, 3.50, 200),
            _candidate(2, 3.00, 600),
            _candidate(3, 3.20, 1000),
        ]
        result = plan_fueling(
            candidates=cands,
            total_route_miles=1300.0,
            max_range_miles=RANGE,
            miles_per_gallon=MPG,
            tank_capacity=TANK,
        )
        manual = sum(s.gallons * s.station.price for s in result.fuel_stops)
        self.assertAlmostEqual(result.total_fuel_cost, manual, places=4)
