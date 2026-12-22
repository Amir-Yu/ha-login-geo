"""Offline mini-map of a located IP, drawn from the bundled country borders.

No tiles and no network: the notification shows the picture inline as a
``data:image/svg+xml`` image (Home Assistant's markdown sanitizer allows data
images, but strips ``style`` and ``<style>``, so every colour is an attribute).
"""

from __future__ import annotations

import base64
import math

from .geo_offline import CountryLocator, Ring

WIDTH = 480
HEIGHT = 270
KM_PER_DEG = 111.2

SEA = "#cfe4f2"
LAND = "#f3f0e8"
TARGET = "#f7d9a0"
BORDER = "#9fb0ba"
MARKER = "#e53935"
INK = "#37474f"


def _clip_edge(ring: Ring, inside, cross) -> Ring:  # noqa: ANN001
    out: Ring = []
    if not ring:
        return out
    prev = ring[-1]
    for cur in ring:
        if inside(cur):
            if not inside(prev):
                out.append(cross(prev, cur))
            out.append(cur)
        elif inside(prev):
            out.append(cross(prev, cur))
        prev = cur
    return out


def clip_ring(ring: Ring, minx: float, miny: float, maxx: float, maxy: float) -> Ring:
    """Sutherland-Hodgman clip of a polygon ring to a rectangle."""

    def at_x(x: float):  # noqa: ANN202
        return lambda a, b: (x, a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]))

    def at_y(y: float):  # noqa: ANN202
        return lambda a, b: (a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]), y)

    ring = _clip_edge(ring, lambda p: p[0] >= minx, at_x(minx))
    ring = _clip_edge(ring, lambda p: p[0] <= maxx, at_x(maxx))
    ring = _clip_edge(ring, lambda p: p[1] >= miny, at_y(miny))
    return _clip_edge(ring, lambda p: p[1] <= maxy, at_y(maxy))


def _nice_km(target: float) -> int:
    for step in (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if step >= target:
            return step
    return 1000


def render_map_svg(
    locator: CountryLocator,
    lat: float,
    lon: float,
    country_iso: str | None = None,
    accuracy_km: int | None = None,
) -> str:
    """Return an SVG string with the point, its accuracy circle and nearby borders."""
    half_lat = 3.0 if (accuracy_km or 0) >= 100 else 1.5
    half_lon = half_lat * (WIDTH / HEIGHT) / max(math.cos(math.radians(lat)), 0.2)
    minx, maxx = lon - half_lon, lon + half_lon
    miny, maxy = lat - half_lat, lat + half_lat
    sx = WIDTH / (maxx - minx)
    sy = HEIGHT / (maxy - miny)

    def project(pt: tuple[float, float]) -> str:
        return f"{(pt[0] - minx) * sx:.1f},{(maxy - pt[1]) * sy:.1f}"

    land: list[str] = []
    target: list[str] = []
    for iso, polys in locator.shapes_in((minx, miny, maxx, maxy)):
        bucket = target if iso == country_iso else land
        for poly in polys:
            for ring in poly:
                clipped = clip_ring(ring, minx, miny, maxx, maxy)
                if len(clipped) >= 3:
                    bucket.append("M" + "L".join(project(p) for p in clipped) + "Z")

    cx, cy = (lon - minx) * sx, (maxy - lat) * sy
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}">',
        f'<clipPath id="c"><rect width="{WIDTH}" height="{HEIGHT}" rx="10"/></clipPath>',
        '<g clip-path="url(#c)">',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{SEA}"/>',
    ]
    for paths, fill in ((land, LAND), (target, TARGET)):
        if paths:
            parts.append(
                f'<path d="{"".join(paths)}" fill="{fill}" fill-rule="evenodd" '
                f'stroke="{BORDER}" stroke-width="1" stroke-linejoin="round"/>'
            )
    if accuracy_km:
        radius = max(accuracy_km / KM_PER_DEG * sy, 8.0)
        parts.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius:.1f}" fill="{MARKER}" '
            f'fill-opacity="0.15" stroke="{MARKER}" stroke-opacity="0.5" stroke-width="1"/>'
        )
    parts.append(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="6" fill="{MARKER}" stroke="#fff" stroke-width="2"/>'
    )
    # scale bar
    km = _nice_km(WIDTH * 0.2 / sx * KM_PER_DEG * math.cos(math.radians(lat)))
    bar = km / (KM_PER_DEG * math.cos(math.radians(lat))) * sx
    parts.append(
        f'<g transform="translate(14,{HEIGHT - 16})">'
        f'<path d="M0,-5V0H{bar:.1f}V-5" fill="none" stroke="{INK}" stroke-width="2"/>'
        f'<text x="{bar + 6:.1f}" y="1" font-family="sans-serif" font-size="11" fill="{INK}">'
        f"{km} km</text></g>"
    )
    parts.append("</g></svg>")
    return "".join(parts)


def svg_data_uri(svg: str) -> str:
    """Wrap an SVG for use as an <img src>."""
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
