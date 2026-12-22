"""Offline map tests."""

from __future__ import annotations

import base64

from custom_components.login_geo.geo_offline import DATA_FILE, CountryLocator
from custom_components.login_geo.map_render import clip_ring, render_map_svg, svg_data_uri


def test_clip_ring_to_rectangle() -> None:
    square = [(-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)]
    clipped = clip_ring(square, 0, 0, 1, 1)
    assert sorted(set(clipped)) == [(0, 0), (0, 1), (1, 0), (1, 1)]
    assert clip_ring([(10.0, 10.0), (11.0, 10.0), (11.0, 11.0)], 0, 0, 1, 1) == []


def test_render_israel_marks_point_and_highlights_country() -> None:
    svg = render_map_svg(CountryLocator.load(DATA_FILE), 31.97, 34.80, "IL", 20)
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "#e53935" in svg and "#f7d9a0" in svg and " km</text>" in svg
    assert len(svg) < 50_000


def test_render_open_sea_still_works() -> None:
    svg = render_map_svg(CountryLocator.load(DATA_FILE), 0.0, -30.0, None, None)
    assert "<circle" in svg


def test_data_uri_roundtrip() -> None:
    uri = svg_data_uri("<svg/>")
    assert uri.startswith("data:image/svg+xml;base64,")
    assert base64.b64decode(uri.split(",", 1)[1]) == b"<svg/>"
