"""Fuel station data loader + KD-tree spatial index.

Loads `data/fuel-prices.csv`, joins each row's (City, State) to a centroid
lat/lng from `data/us-cities.csv`, and builds an in-memory cKDTree for
fast geographic queries. The processed data is cached as a pickle so
subsequent app starts are instant.
"""
from __future__ import annotations

import csv
import logging
import math
import pickle
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from django.conf import settings
from scipy.spatial import cKDTree

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Station:
    truckstop_id: int
    name: str
    address: str
    city: str
    state: str
    lat: float
    lng: float
    price: float

    def to_dict(self) -> dict:
        return {
            "truckstop_id": self.truckstop_id,
            "name": self.name,
            "address": self.address,
            "city": self.city,
            "state": self.state,
            "lat": self.lat,
            "lng": self.lng,
            "price": self.price,
        }


class StationIndex:
    """Container for the loaded stations + their KD-tree."""

    def __init__(self, stations: list[Station]):
        self.stations = stations
        if not stations:
            self.tree: Optional[cKDTree] = None
            self.coords = np.empty((0, 2))
        else:
            self.coords = np.array([(s.lat, s.lng) for s in stations])
            # KD-tree on (lat, lng) directly. Distances in degrees aren't
            # geographically meaningful, but we use the tree only to *prune*
            # candidates by a generous radius, then re-check with haversine.
            self.tree = cKDTree(self.coords)

    def query_radius(self, lat: float, lng: float, miles: float) -> list[int]:
        """Return indices of stations within `miles` (approx) of (lat, lng)."""
        if self.tree is None:
            return []
        # 1 degree latitude ≈ 69 miles. Use latitude-only conversion as a
        # generous upper bound; we still verify with true haversine downstream.
        radius_deg = miles / 69.0
        idxs = self.tree.query_ball_point([lat, lng], r=radius_deg)
        return list(idxs)


# --- Loaders ---


def _load_city_lookup(path: Path) -> dict[tuple[str, str], tuple[float, float]]:
    """Parse data/us-cities.csv -> {(city_lower, STATE): (lat, lng)}."""
    if not path.exists():
        raise FileNotFoundError(
            f"Missing US cities lookup at {path}. "
            f"Run: python data/setup_data.py"
        )
    out: dict[tuple[str, str], tuple[float, float]] = {}
    with path.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                city = row["city"].strip()
                state = row["state"].strip().upper()
                lat = float(row["lat"])
                lng = float(row["lng"])
            except (KeyError, ValueError):
                continue
            if not city or not state:
                continue
            out[(city.lower(), state)] = (lat, lng)
    return out


def _load_stations_from_csv(
    fuel_csv: Path, city_lookup: dict[tuple[str, str], tuple[float, float]]
) -> list[Station]:
    """Read the OPIS-style fuel CSV, join cities, and return Station objects."""
    if not fuel_csv.exists():
        raise FileNotFoundError(
            f"Missing fuel price CSV at {fuel_csv}. "
            f"Save the assignment's CSV to that path."
        )

    stations: list[Station] = []
    seen: set[tuple[int, float]] = set()  # de-dup (truckstop_id, price)
    unmatched_cities: set[tuple[str, str]] = set()
    rows_read = 0

    with fuel_csv.open(encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows_read += 1
            try:
                tid = int(row["OPIS Truckstop ID"])
                name = row["Truckstop Name"].strip()
                address = row["Address"].strip()
                city = row["City"].strip().rstrip()
                state = row["State"].strip().upper()
                price = float(row["Retail Price"])
            except (KeyError, ValueError):
                continue
            if math.isnan(price) or price <= 0:
                continue

            coords = city_lookup.get((city.lower(), state))
            if coords is None:
                unmatched_cities.add((city, state))
                continue

            key = (tid, round(price, 4))
            if key in seen:
                continue
            seen.add(key)

            stations.append(
                Station(
                    truckstop_id=tid,
                    name=name,
                    address=address,
                    city=city,
                    state=state,
                    lat=coords[0],
                    lng=coords[1],
                    price=price,
                )
            )

    if unmatched_cities:
        log.warning(
            "Could not geocode %d unique (city, state) pairs (sample: %s)",
            len(unmatched_cities),
            list(sorted(unmatched_cities))[:5],
        )
    log.info(
        "Loaded %d fuel stations from %d CSV rows (cache: %s)",
        len(stations),
        rows_read,
        fuel_csv,
    )
    return stations


# --- Public singleton accessor ---

_INDEX: Optional[StationIndex] = None
_LOCK = threading.Lock()


def get_station_index(force_reload: bool = False) -> StationIndex:
    """Return the lazily-loaded global StationIndex.

    First call loads (or rebuilds) the cache file. Subsequent calls are O(1).
    Thread-safe.
    """
    global _INDEX
    if _INDEX is not None and not force_reload:
        return _INDEX

    with _LOCK:
        if _INDEX is not None and not force_reload:
            return _INDEX

        pkl: Path = settings.STATIONS_PICKLE
        fuel_csv: Path = settings.FUEL_PRICES_CSV
        cities_csv: Path = settings.US_CITIES_CSV

        # Use cached pickle if it's newer than both source CSVs.
        if (
            pkl.exists()
            and not force_reload
            and pkl.stat().st_mtime
            >= max(
                fuel_csv.stat().st_mtime if fuel_csv.exists() else 0,
                cities_csv.stat().st_mtime if cities_csv.exists() else 0,
            )
        ):
            try:
                with pkl.open("rb") as f:
                    stations = pickle.load(f)
                log.info("Loaded %d stations from cache: %s", len(stations), pkl)
                _INDEX = StationIndex(stations)
                return _INDEX
            except Exception as exc:
                log.warning("Cache pickle unreadable (%s); rebuilding.", exc)

        city_lookup = _load_city_lookup(cities_csv)
        stations = _load_stations_from_csv(fuel_csv, city_lookup)

        try:
            pkl.parent.mkdir(parents=True, exist_ok=True)
            with pkl.open("wb") as f:
                pickle.dump(stations, f, protocol=pickle.HIGHEST_PROTOCOL)
            log.info("Cached station data to %s", pkl)
        except Exception as exc:
            log.warning("Could not write station cache (%s); continuing.", exc)

        _INDEX = StationIndex(stations)
        return _INDEX
