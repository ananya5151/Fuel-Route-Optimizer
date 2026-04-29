"""Unit tests for the geo utilities."""
from __future__ import annotations

import math

from django.test import TestCase

from route_optimizer.utils.geo import (
    cumulative_distances,
    haversine_miles,
    in_us_bbox,
    point_at_distance_along,
    project_point_onto_polyline,
)


class HaversineTests(TestCase):
    def test_zero_distance(self):
        self.assertEqual(haversine_miles(40.0, -74.0, 40.0, -74.0), 0.0)

    def test_nyc_to_la(self):
        # NYC ~ (40.7128, -74.0060), LA ~ (34.0522, -118.2437)
        d = haversine_miles(40.7128, -74.0060, 34.0522, -118.2437)
        # Real great-circle distance is ~2,445 mi
        self.assertAlmostEqual(d, 2445, delta=10)

    def test_one_degree_lat(self):
        # 1 degree of latitude is ~69 miles anywhere on the globe
        d = haversine_miles(40.0, -74.0, 41.0, -74.0)
        self.assertAlmostEqual(d, 69.0, delta=0.5)


class CumulativeAndProjectionTests(TestCase):
    def test_cumulative_distances(self):
        # A simple 3-vertex polyline north along longitude -74
        coords = [(40.0, -74.0), (41.0, -74.0), (42.0, -74.0)]
        cum = cumulative_distances(coords)
        self.assertEqual(len(cum), 3)
        self.assertEqual(cum[0], 0.0)
        self.assertAlmostEqual(cum[1], 69.0, delta=0.5)
        self.assertAlmostEqual(cum[2], 138.0, delta=1.0)

    def test_project_point_on_polyline(self):
        # Point exactly on a vertex projects to that vertex (~0 mi perp)
        coords = [(40.0, -74.0), (41.0, -74.0), (42.0, -74.0)]
        cum = cumulative_distances(coords)
        perp, along = project_point_onto_polyline((41.0, -74.0), coords, cum)
        self.assertLess(perp, 0.5)  # essentially zero
        self.assertAlmostEqual(along, 69.0, delta=1.0)

    def test_project_point_off_polyline(self):
        # Point 0.1 deg east of a vertex: ~5.3 mi at 41 deg latitude
        coords = [(40.0, -74.0), (41.0, -74.0), (42.0, -74.0)]
        cum = cumulative_distances(coords)
        perp, along = project_point_onto_polyline((41.0, -73.9), coords, cum)
        # 0.1 degree of longitude at lat 41 ~= 5.2 miles
        self.assertAlmostEqual(perp, 5.2, delta=0.5)
        self.assertAlmostEqual(along, 69.0, delta=1.0)


class PointAtDistanceTests(TestCase):
    def test_clamping(self):
        coords = [(40.0, -74.0), (41.0, -74.0)]
        cum = cumulative_distances(coords)
        self.assertEqual(point_at_distance_along(coords, cum, -10), coords[0])
        self.assertEqual(point_at_distance_along(coords, cum, 9999), coords[-1])

    def test_midpoint(self):
        coords = [(40.0, -74.0), (41.0, -74.0)]
        cum = cumulative_distances(coords)
        mid = point_at_distance_along(coords, cum, cum[-1] / 2)
        self.assertAlmostEqual(mid[0], 40.5, places=2)
        self.assertAlmostEqual(mid[1], -74.0, places=2)


class BboxTests(TestCase):
    def test_contiguous_us(self):
        self.assertTrue(in_us_bbox(32.7767, -96.7970))   # Dallas, TX
        self.assertTrue(in_us_bbox(40.7128, -74.0060))   # NYC
        self.assertTrue(in_us_bbox(47.6062, -122.3321))  # Seattle

    def test_outside_us(self):
        self.assertFalse(in_us_bbox(51.5074, -0.1278))   # London
        self.assertFalse(in_us_bbox(-33.8688, 151.2093)) # Sydney
        self.assertFalse(in_us_bbox(19.4326, -99.1332))  # Mexico City
