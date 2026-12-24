"""Street-level map of a located IP from OpenStreetMap tiles.

Home Assistant downloads the few 256 px tiles around the point, stitches them
into one JPEG with Pillow, draws the accuracy circle, a pin and the required
attribution, and the notification shows the result inline as a data: image.
The browser never contacts OpenStreetMap; the only thing OSM sees is Home
Assistant asking for the tiles of an area.

Usage policy (https://operations.osmfoundation.org/policies/tiles/): identify
the app in the User-Agent, cache tiles, and stay light. Tiles are cached in
memory and the number of fresh maps per hour is capped; past the cap the caller
falls back to the offline border map.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import math
import time
from collections import OrderedDict, deque

import aiohttp

_LOGGER = logging.getLogger(__name__)

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
USER_AGENT = "HomeAssistant-LoginGeo/0.2.1 (+https://github.com/Amir-Yu/ha-login-geo)"
TIMEOUT = aiohttp.ClientTimeout(total=8)
TILE = 256
WIDTH = 600
HEIGHT = 340
MAX_MAPS_PER_HOUR = 12
TILE_CACHE_SIZE = 96
MAX_TILE_BYTES = 512 * 1024
PIN = (42, 129, 203)
ATTRIBUTION = "© OpenStreetMap contributors"


def zoom_for(accuracy_km: int | None) -> int:
    """Pick a zoom that shows the accuracy circle with some street context."""
    acc = accuracy_km or 0
    if acc <= 10:
        return 14
    if acc <= 25:
        return 13
    if acc <= 60:
        return 12
    if acc <= 150:
        return 10
    return 8


def world_pixel(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Web-Mercator pixel position of a coordinate at a zoom level."""
    lat = max(min(lat, 85.0511), -85.0511)
    scale = TILE * 2**zoom
    x = (lon + 180.0) / 360.0 * scale
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * scale
    return x, y


def tiles_needed(px: float, py: float, zoom: int) -> list[tuple[int, int]]:
    """Tile (x, y) pairs that cover the canvas centred on a world pixel."""
    n = 2**zoom
    x0, x1 = int((px - WIDTH / 2) // TILE), int((px + WIDTH / 2) // TILE)
    y0, y1 = int((py - HEIGHT / 2) // TILE), int((py + HEIGHT / 2) // TILE)
    return [(x % n, y) for y in range(max(y0, 0), min(y1, n - 1) + 1) for x in range(x0, x1 + 1)]


def compose(
    tiles: dict[tuple[int, int, int], bytes],
    lat: float,
    lon: float,
    zoom: int,
    accuracy_km: int | None,
) -> bytes:
    """Stitch tiles, draw circle + pin + attribution, return JPEG bytes (blocking)."""
    from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415

    px, py = world_pixel(lat, lon, zoom)
    left, top = px - WIDTH / 2, py - HEIGHT / 2
    n = 2**zoom
    canvas = Image.new("RGB", (WIDTH, HEIGHT), (221, 221, 221))
    for x in range(int(left // TILE), int((left + WIDTH) // TILE) + 1):
        for y in range(int(top // TILE), int((top + HEIGHT) // TILE) + 1):
            data = tiles.get((zoom, x % n, y))
            if data is not None:
                tile = Image.open(io.BytesIO(data), formats=("PNG",)).convert("RGB")
                canvas.paste(tile, (round(x * TILE - left), round(y * TILE - top)))

    cx, cy = WIDTH / 2, HEIGHT / 2
    layer = Image.new("RGBA", (WIDTH * 4, HEIGHT * 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    metres_per_px = 156543.03 * math.cos(math.radians(lat)) / 2**zoom
    r = accuracy_km * 1000 / metres_per_px if accuracy_km else 0.0
    if 0 < r <= HEIGHT / 2 - 10:  # only when the circle fits; the text says ±km anyway
        r = max(r, 14.0) * 4
        draw.ellipse(
            (cx * 4 - r, cy * 4 - r, cx * 4 + r, cy * 4 + r),
            fill=(*PIN, 40),
            outline=(*PIN, 140),
            width=4,
        )
    # pin: tip at the point, round head above it
    tip, head_r, head_y = (cx * 4, cy * 4), 13 * 4, cy * 4 - 30 * 4
    draw.polygon([tip, (cx * 4 - 11 * 4, head_y + 6 * 4), (cx * 4 + 11 * 4, head_y + 6 * 4)], fill=(*PIN, 255))
    draw.ellipse((cx * 4 - head_r, head_y - head_r, cx * 4 + head_r, head_y + head_r), fill=(*PIN, 255))
    draw.ellipse((cx * 4 - 5 * 4, head_y - 5 * 4, cx * 4 + 5 * 4, head_y + 5 * 4), fill=(255, 255, 255, 255))
    layer = layer.resize((WIDTH, HEIGHT), Image.LANCZOS)
    canvas = Image.alpha_composite(canvas.convert("RGBA"), layer).convert("RGB")

    try:
        font = ImageFont.load_default(size=11)
    except TypeError:  # very old Pillow
        font = ImageFont.load_default()
    d = ImageDraw.Draw(canvas)
    w = d.textlength(ATTRIBUTION, font=font)
    d.rectangle((WIDTH - w - 10, HEIGHT - 17, WIDTH, HEIGHT), fill=(255, 255, 255))
    d.text((WIDTH - w - 5, HEIGHT - 15), ATTRIBUTION, fill=(60, 60, 60), font=font)

    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue()


class TileMapper:
    """Fetches tiles (cached, rate-limited) and builds the map image."""

    def __init__(self, session: aiohttp.ClientSession, run_blocking) -> None:  # noqa: ANN001
        self._session = session
        self._run_blocking = run_blocking
        self._tiles: OrderedDict[tuple[int, int, int], bytes] = OrderedDict()
        self._renders: deque[float] = deque()

    def _allow_render(self) -> bool:
        now = time.monotonic()
        while self._renders and now - self._renders[0] > 3600:
            self._renders.popleft()
        if len(self._renders) >= MAX_MAPS_PER_HOUR:
            return False
        self._renders.append(now)
        return True

    async def _tile(self, z: int, x: int, y: int) -> bytes:
        key = (z, x, y)
        if key in self._tiles:
            self._tiles.move_to_end(key)
            return self._tiles[key]
        async with self._session.get(
            TILE_URL.format(z=z, x=x, y=y),
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        ) as resp:
            resp.raise_for_status()
            body = bytearray()
            async for chunk in resp.content.iter_chunked(65536):
                body += chunk
                if len(body) > MAX_TILE_BYTES:
                    raise ValueError("map tile too large")
            data = bytes(body)
        self._tiles[key] = data
        if len(self._tiles) > TILE_CACHE_SIZE:
            self._tiles.popitem(last=False)
        return data

    async def render(
        self, lat: float, lon: float, accuracy_km: int | None
    ) -> str | None:
        """Return a data: URI with the map, or None (rate limit, network, no Pillow)."""
        if not self._allow_render():
            _LOGGER.debug("Login Geo: street-map limit reached, using the offline map")
            return None
        zoom = zoom_for(accuracy_km)
        px, py = world_pixel(lat, lon, zoom)
        wanted = tiles_needed(px, py, zoom)
        try:
            blobs = await asyncio.gather(*(self._tile(zoom, x, y) for x, y in wanted))
            tiles = {(zoom, x, y): b for (x, y), b in zip(wanted, blobs, strict=True)}
            jpeg = await self._run_blocking(compose, tiles, lat, lon, zoom, accuracy_km)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Login Geo: street map unavailable (%s), using the offline map", err)
            return None
        return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
