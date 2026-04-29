# Fuel Route Optimizer

Django REST API that takes a US start and end location, computes the
driving route, and returns the **cheapest fueling plan** for a vehicle
with a 500-mile range and 10 MPG, drawing fuel prices from the bundled
truck-stop dataset (~8,000 stations).

## Features

- **`POST /api/route-optimize/`** — single endpoint, JSON in, JSON out.
- **OSRM** (no API key) for routing, with **OpenRouteService** as a
  graceful fallback if you set `ORS_API_KEY`.
- **Greedy fuel optimiser with look-ahead** — provably optimal for the
  classic 1-D fueling problem (constant MPG + tank cap).
- **scipy `cKDTree`** spatial index over all stations for fast nearest-
  neighbour queries against the route polyline.
- **Disk + in-memory caching** of the preprocessed station data, route
  responses, and geocoding lookups.
- **Defensive geocoding**: bundled offline US-cities lookup (Census
  Gazetteer) handles the common "City, ST" inputs without any network
  call; Nominatim is the fallback for free-form addresses.

## Architecture

```
fuel-route-optimizer/
├── config/                       # Django project settings
├── data/
│   ├── fuel-prices.csv           # the assignment's fuel-price dataset (you supply this)
│   ├── us-cities.csv             # built by setup_data.py — city → lat/lng lookup
│   └── setup_data.py             # one-time downloader for us-cities.csv
├── postman/
│   └── FuelRouteOptimizer.postman_collection.json
└── route_optimizer/              # the app
    ├── views.py                  # API layer
    ├── serializers.py
    ├── services/
    │   ├── routing.py            # OSRM + ORS clients, cached
    │   ├── stations.py           # CSV loader + KD-tree
    │   ├── geocoding.py          # offline + Nominatim
    │   └── optimizer.py          # the fuel-stop greedy algorithm
    ├── utils/
    │   ├── geo.py                # haversine, polyline projection
    │   └── cache.py              # @memoize decorator
    └── tests/
```

## Quick start

### 1. Install dependencies

```bash
cd fuel-route-optimizer
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Add the fuel-price dataset

Copy the `fuel-prices-for-be-assessment.csv` from the assignment to:

```
data/fuel-prices.csv
```

(The repo expects exactly that filename. If yours has a different name,
either rename it or set `FUEL_PRICES_CSV` in `config/settings.py`.)

### 3. Build the offline city lookup (one-time, ~10 sec)

```bash
python data/setup_data.py
```

This downloads the **US Census 2023 Places Gazetteer** (public domain,
no API key) and writes `data/us-cities.csv` with ~30,000 (city, state,
lat, lng) rows. The script is idempotent — re-running is a no-op unless
you delete the output file.

### 4. (Optional) Configure environment

```bash
cp .env.example .env
# Edit .env if you want to set ORS_API_KEY for the routing fallback,
# or change the OSRM/Nominatim URLs.
```

### 5. Run

```bash
python manage.py migrate     # creates a tiny sqlite db (Django needs one)
python manage.py runserver
```

The first request triggers a one-time station-load (~3 sec) and caches
the result to `cache/stations.pkl`. Subsequent restarts are instant.

## Example request / response

### `curl`

```bash
curl -X POST http://127.0.0.1:8000/api/route-optimize/ \
  -H "Content-Type: application/json" \
  -d '{"start_location": "Dallas, TX", "end_location": "Chicago, IL"}'
```

### Response (abridged)

```json
{
  "route": {
    "distance_miles": 967.42,
    "duration_seconds": 53280,
    "start": {"lat": 32.7767, "lng": -96.7970, "query": "Dallas, TX"},
    "end":   {"lat": 41.8500, "lng": -87.6500, "query": "Chicago, IL"},
    "geometry": [[32.7767, -96.7970], [32.78, -96.80], ...]
  },
  "fuel_stops": [
    {
      "name": "LOVES TRAVEL STOP #205",
      "address": "I-35 & I-44, EXIT 137",
      "city": "Oklahoma City",
      "state": "OK",
      "lat": 35.4676,
      "lng": -97.5164,
      "price_per_gallon": 3.319,
      "gallons_filled": 28.5,
      "cost": 94.59,
      "miles_into_route": 207.3
    },
    {
      "name": "PILOT TRAVEL CENTER #12",
      "address": "I-44, EXIT 4",
      "city": "Joplin",
      "state": "MO",
      "lat": 37.0842,
      "lng": -94.5133,
      "price_per_gallon": 3.099,
      "gallons_filled": 18.3,
      "cost": 56.71,
      "miles_into_route": 489.0
    }
  ],
  "total_fuel_cost": 151.30,
  "total_gallons_purchased": 46.8
}
```

### Postman

Import `postman/FuelRouteOptimizer.postman_collection.json`. It includes
four sample requests — happy path, short trip, cross-country, and an
invalid request demonstrating the 400 response.

## Algorithm: how the fuel optimiser works

We model the trip as a 1-D path. The classical *gas-station problem*
greedy is provably optimal here:

> Walk the route in order. At each station you can reach, look at the
> **first cheaper station within your remaining range**. If one exists,
> buy *just enough* fuel to reach it. If none exists, **fill up here**
> — you'll be burning this expensive fuel for as far as possible before
> the next refill.

The vehicle starts with a full tank (we assume the driver fueled up at
home). The first stop is the first *useful* refuel along the way.
Partial fills are allowed; total purchase per stop is bounded by the
50-gal tank capacity.

Reference: Khuller, Malekian, Mestre — *"To Fill or Not to Fill: The
Gas Station Problem"*, ESA 2007.

### Why greedy and not DP?

For ~50–500 candidate stations on a single route, DP would compute
thousands of dominated states. The greedy rule above is both faster
(`O(N)` after sorting) and easier to reason about. We verified it
empirically against a brute-force search on small synthetic instances
in `test_optimizer.py`.

### Snapping stations to the route

1. Sample the polyline every ~25 mi and run a KD-tree radius query
   (radius = `SNAP_RADIUS_MILES + 25`) at each sample to collect
   candidates. This prunes ~8,000 stations down to a few hundred.
2. For each candidate, project its (lat, lng) onto the polyline using
   an equirectangular approximation, then verify the perpendicular
   distance with full haversine. Stations beyond `SNAP_RADIUS_MILES`
   (default 10 mi) are dropped.
3. Sort by along-route distance — this is the order the greedy walks.

## Configuration

All settings live in `config/settings.py` and can be overridden via
`.env`:

| Setting              | Default                              | Purpose                       |
| -------------------- | ------------------------------------ | ----------------------------- |
| `MAX_RANGE_MILES`    | 500                                  | Vehicle range on a full tank  |
| `MILES_PER_GALLON`   | 10                                   | Vehicle fuel economy          |
| `TANK_CAPACITY_GALLONS` | 50 (derived)                       | Maximum purchase per stop     |
| `SNAP_RADIUS_MILES`  | 10                                   | Perp distance for "on route"  |
| `OSRM_URL`           | `https://router.project-osrm.org`    | Routing primary               |
| `ORS_API_KEY`        | (empty)                              | Routing fallback API key      |
| `NOMINATIM_URL`      | `https://nominatim.openstreetmap.org` | Free-form geocoding fallback |
| `HTTP_TIMEOUT`       | 15                                   | Seconds per outbound request  |

## Testing

```bash
python manage.py test
```

We test:

- **`test_geo.py`** — haversine accuracy (NYC→LA = 2,445 ± 10 mi),
  polyline projection, distance interpolation, US bbox checks.
- **`test_optimizer.py`** — synthetic routes with planted stations
  exercising every code path: short route (no stops), no stations
  (error), cheapest-in-reach picked, look-ahead avoids expensive stops,
  fill-up-when-nothing-cheaper, stranded-on-large-gap, total-cost
  invariant.
- **`test_api.py`** — DRF endpoint with mocked geocoding/routing for
  happy path, 400 (missing fields), 404 (bad location), 400 (outside
  US), 502 (routing failure).

## Error responses

| Status | When                                                       |
| ------ | ---------------------------------------------------------- |
| 400    | Validation failure (missing/empty fields), location is non-US |
| 404    | Geocoding failed for one of the inputs                     |
| 422    | No feasible fueling plan (route gap > range, no stations)  |
| 500    | Server-side data missing (e.g. `fuel-prices.csv` not provided) |
| 502    | Both routing providers failed                              |

All error responses follow `{"error": "...", "detail": "..."}`.

## Caching

- **`cache/stations.pkl`** — preprocessed station list (built on first
  run; rebuilt automatically if either source CSV is newer).
- **Django `LocMemCache`** — caches geocoding lookups (24h) and route
  responses (1h) by rounded coordinates. Drop in Redis by changing
  `CACHES["default"]["BACKEND"]` if you want cross-process sharing.

## Out of scope (future work)

- Truck-specific routing constraints (height/weight/HazMat).
- Time-of-day / dynamic pricing.
- Multi-segment trips with required waypoints.
- Persistent user accounts.
- Production-grade rate limiting against the public OSRM and Nominatim
  servers — for real deployment, run your own OSRM and use a paid
  geocoder.

## License

MIT.
