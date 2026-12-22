"""Offline point-in-polygon lookup: coordinates -> ISO country code.

Borders: Natural Earth admin-0 countries (public domain), simplified by
scripts/build_countries.py. Coordinates never leave the Home Assistant host.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from homeassistant.core import HomeAssistant

from .const import DOMAIN

DATA_FILE = Path(__file__).parent / "data" / "countries.geojson.gz"

type Ring = list[tuple[float, float]]
type Polygon = list[Ring]  # outer ring first, then holes


def _in_ring(x: float, y: float, ring: Ring) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _in_polygon(x: float, y: float, poly: Polygon) -> bool:
    if not _in_ring(x, y, poly[0]):
        return False
    return not any(_in_ring(x, y, hole) for hole in poly[1:])


class CountryLocator:
    """Find the country that contains a coordinate."""

    def __init__(
        self,
        countries: list[tuple[str, tuple[float, float, float, float], list[Polygon]]],
    ) -> None:
        self._countries = countries

    @classmethod
    def load(cls, path: Path) -> CountryLocator:
        """Load the gzip GeoJSON file (blocking; run in an executor)."""
        data = json.loads(gzip.decompress(path.read_bytes()))
        countries = []
        for feat in data["features"]:
            geom = feat["geometry"]
            raw = (
                [geom["coordinates"]]
                if geom["type"] == "Polygon"
                else geom["coordinates"]
            )
            polys: list[Polygon] = [
                [[(pt[0], pt[1]) for pt in ring] for ring in poly] for poly in raw
            ]
            xs = [pt[0] for poly in polys for pt in poly[0]]
            ys = [pt[1] for poly in polys for pt in poly[0]]
            countries.append(
                (feat["properties"]["iso"], (min(xs), min(ys), max(xs), max(ys)), polys)
            )
        return cls(countries)

    def shapes_in(
        self, bbox: tuple[float, float, float, float]
    ) -> list[tuple[str, list[Polygon]]]:
        """Countries (iso, polygons) whose bounding box touches (minx, miny, maxx, maxy)."""
        minx, miny, maxx, maxy = bbox
        return [
            (iso, polys)
            for iso, (cx0, cy0, cx1, cy1), polys in self._countries
            if cx0 <= maxx and cx1 >= minx and cy0 <= maxy and cy1 >= miny
        ]

    def country_at(self, lat: float, lon: float) -> str | None:
        """Return the ISO alpha-2 code at (lat, lon), or None (sea, no match)."""
        x, y = float(lon), float(lat)
        for iso, (minx, miny, maxx, maxy), polys in self._countries:
            if not (minx <= x <= maxx and miny <= y <= maxy):
                continue
            if any(_in_polygon(x, y, poly) for poly in polys):
                return iso
        return None


async def async_get_locator(hass: HomeAssistant) -> CountryLocator:
    """Load the locator once and keep it in hass.data."""
    store = hass.data.setdefault(DOMAIN, {})
    if "locator" not in store:
        store["locator"] = await hass.async_add_executor_job(
            CountryLocator.load, DATA_FILE
        )
    return store["locator"]
