"""Geocoding the user's start/end input strings.

Strategy:
  1) Try the bundled offline city lookup first (free, instant). The user
     typically writes "City, ST" or "City, State" — we parse that and check.
  2) Fall back to OpenStreetMap Nominatim if the offline lookup misses.

Results are cached via Django's cache backend so repeat queries don't hit
the network.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

import requests
from django.conf import settings

from ..utils.cache import memoize
from .stations import _load_city_lookup

log = logging.getLogger(__name__)


# Two-letter -> full mapping (and reverse) for "Dallas, Texas" inputs.
_STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
    "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC",
    "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC",
}


class GeocodeError(Exception):
    """Raised when an input string can't be resolved to coordinates."""


def _parse_city_state(text: str) -> Optional[tuple[str, str]]:
    """Parse 'City, ST' or 'City, State Name'. Returns (city, ST) or None."""
    parts = [p.strip() for p in text.split(",")]
    if len(parts) < 2:
        return None
    city = parts[0]
    tail = parts[-1].strip()
    if not city or not tail:
        return None
    # Try 2-letter code first
    if re.fullmatch(r"[A-Za-z]{2}", tail):
        return city, tail.upper()
    # Try full state name
    code = _STATE_NAMES.get(tail.lower())
    if code:
        return city, code
    return None


_CITY_CACHE: Optional[dict] = None


def _city_lookup() -> dict:
    global _CITY_CACHE
    if _CITY_CACHE is None:
        _CITY_CACHE = _load_city_lookup(settings.US_CITIES_CSV)
    return _CITY_CACHE


def _offline_geocode(text: str) -> Optional[tuple[float, float]]:
    parsed = _parse_city_state(text)
    if parsed is None:
        return None
    city, state = parsed
    return _city_lookup().get((city.lower(), state))


def _nominatim_geocode(text: str) -> Optional[tuple[float, float]]:
    """Hit OSM Nominatim. Returns (lat, lng) or None."""
    url = f"{settings.NOMINATIM_URL}/search"
    params = {
        "q": text,
        "format": "json",
        "limit": "1",
        "countrycodes": "us",
        "addressdetails": "0",
    }
    headers = {"User-Agent": settings.NOMINATIM_USER_AGENT}
    try:
        resp = requests.get(
            url, params=params, headers=headers, timeout=settings.HTTP_TIMEOUT
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.warning("Nominatim request failed for %r: %s", text, exc)
        return None
    data = resp.json()
    if not data:
        return None
    try:
        return float(data[0]["lat"]), float(data[0]["lon"])
    except (KeyError, ValueError, IndexError):
        return None


@memoize("geocode", ttl=86400)
def geocode(text: str) -> tuple[float, float]:
    """Geocode an input string to (lat, lng). Cached for 24h."""
    if not text or not text.strip():
        raise GeocodeError("Location string is empty")

    text = text.strip()

    # 1) Offline fast path
    coords = _offline_geocode(text)
    if coords is not None:
        log.debug("offline geocode hit: %r -> %s", text, coords)
        return coords

    # 2) Nominatim fallback
    coords = _nominatim_geocode(text)
    if coords is not None:
        log.debug("nominatim geocode hit: %r -> %s", text, coords)
        return coords

    raise GeocodeError(f"Could not geocode location: {text!r}")
