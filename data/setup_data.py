"""One-time data setup script.

Run this once after cloning the repo to download the bundled US cities lookup
table. The fuel-prices.csv file is shipped in the repo (committed via the
assignment).

Usage:
    python data/setup_data.py
"""
from __future__ import annotations

import csv
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent
US_CITIES_CSV = DATA_DIR / "us-cities.csv"

# US Census Gazetteer Files - 2023 Places (incorporated cities/towns).
# Public domain, no API key. ~30,000 US places with lat/lng centroids.
GAZETTEER_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2023_Gazetteer/2023_Gaz_place_national.zip"
)


def download_gazetteer() -> bytes:
    """Download the Census places gazetteer zip and return the inner TXT bytes."""
    print(f"Downloading {GAZETTEER_URL} ...", file=sys.stderr)
    req = urllib.request.Request(
        GAZETTEER_URL, headers={"User-Agent": "fuel-route-optimizer/1.0"}
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        zip_bytes = resp.read()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        # The archive contains one .txt file
        names = [n for n in zf.namelist() if n.lower().endswith(".txt")]
        if not names:
            raise RuntimeError(f"No .txt found in zip; contents: {zf.namelist()}")
        return zf.read(names[0])


def write_us_cities_csv(raw: bytes) -> None:
    """Convert tab-delimited gazetteer output to a slim City,State,Lat,Lng CSV.

    The Census gazetteer file has fixed-width-ish trailing spaces after each
    column (esp. the INTPTLONG header and value), so we strip every cell.
    """
    text = raw.decode("utf-8", errors="replace")
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return
    headers = [h.strip() for h in lines[0].split("\t")]
    rows_written = 0
    seen: set[tuple[str, str]] = set()
    with US_CITIES_CSV.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["city", "state", "lat", "lng"])
        for line in lines[1:]:
            cells = [c.strip() for c in line.split("\t")]
            if len(cells) < len(headers):
                continue
            row = dict(zip(headers, cells))
            usps = row.get("USPS", "")
            name = row.get("NAME", "")
            lat = row.get("INTPTLAT", "")
            lng = row.get("INTPTLONG", "")
            if not (usps and name and lat and lng):
                continue
            # Strip "city" / "town" / "CDP" suffixes from NAME for matching
            # e.g. "Dallas city" -> "Dallas"
            simple_name = name
            for suffix in (
                " city",
                " town",
                " village",
                " borough",
                " CDP",
                " municipality",
            ):
                if simple_name.endswith(suffix):
                    simple_name = simple_name[: -len(suffix)]
                    break
            key = (simple_name.lower(), usps.upper())
            if key in seen:
                continue
            seen.add(key)
            writer.writerow([simple_name, usps.upper(), lat, lng])
            rows_written += 1
    print(f"Wrote {rows_written:,} rows to {US_CITIES_CSV}", file=sys.stderr)


def main() -> int:
    if US_CITIES_CSV.exists():
        print(f"{US_CITIES_CSV} already exists; skipping download.", file=sys.stderr)
        print("Delete the file and re-run this script to refresh.", file=sys.stderr)
        return 0
    try:
        raw = download_gazetteer()
    except Exception as exc:
        print(f"ERROR: download failed: {exc}", file=sys.stderr)
        print(
            "You can manually download a US cities CSV with columns "
            "(city, state, lat, lng) and place it at data/us-cities.csv",
            file=sys.stderr,
        )
        return 1
    write_us_cities_csv(raw)
    print("Done.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
