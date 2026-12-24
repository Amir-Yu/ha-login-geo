"""Build custom_components/login_geo/data/countries.geojson.gz from Natural Earth.

Natural Earth data is public domain (https://www.naturalearthdata.com/about/terms-of-use/).

Usage (shapely is a build-time dependency only):
    uv run --with shapely python scripts/build_countries.py --tolerance 0.01
    uv run --with shapely python scripts/build_countries.py --source /path/to/ne_10m_admin_0_countries.geojson
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import tempfile
import urllib.request
from pathlib import Path

import shapely
from shapely.geometry import mapping, shape

SOURCE_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/ca96624a56bd078437bca8184e78163e5039ad19/"
    "geojson/ne_10m_admin_0_countries.geojson"
)
SOURCE_SHA256 = "239eec57ac17f100a11e2536cffc56752c318b50ae765b0918ff7aab4ce8f255"
OUT = (
    Path(__file__).resolve().parent.parent
    / "custom_components/login_geo/data/countries.geojson.gz"
)


def _iso(props: dict) -> str | None:
    for key in ("ISO_A2_EH", "ISO_A2"):
        value = props.get(key)
        if value and value != "-99":
            return value
    return None


def _round(coords):
    if isinstance(coords[0], (int, float)):
        return [round(coords[0], 4), round(coords[1], 4)]
    return [_round(c) for c in coords]


def build(source: Path, tolerance: float) -> int:
    data = json.loads(source.read_text(encoding="utf-8"))
    merged: dict[str, list] = {}
    for feat in data["features"]:
        iso = _iso(feat["properties"])
        if not iso or feat["geometry"] is None:
            continue
        merged.setdefault(iso, []).append(shape(feat["geometry"]))

    features = []
    for iso, geoms in sorted(merged.items()):
        geom = shapely.union_all(geoms) if len(geoms) > 1 else geoms[0]
        geom = shapely.simplify(geom, tolerance, preserve_topology=True)
        if geom.is_empty:
            continue
        gj = mapping(geom)
        features.append(
            {
                "type": "Feature",
                "properties": {"iso": iso},
                "geometry": {
                    "type": gj["type"],
                    "coordinates": _round(gj["coordinates"]),
                },
            }
        )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"type": "FeatureCollection", "features": features}, separators=(",", ":")
    ).encode()
    OUT.write_bytes(gzip.compress(payload, compresslevel=9, mtime=0))
    return OUT.stat().st_size


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tolerance", type=float, default=0.01)
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    source = args.source
    if source is None:
        tmp = Path(tempfile.mkdtemp(prefix="ne-countries-"))
        source = tmp / "ne_10m_admin_0_countries.geojson"
        print(f"Downloading {SOURCE_URL}")
        urllib.request.urlretrieve(SOURCE_URL, source)  # noqa: S310
        if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE_SHA256:
            raise SystemExit("Downloaded borders do not match the pinned checksum")
    size = build(source, args.tolerance)
    print(f"Wrote {OUT} ({size / 1024:.0f} KiB)")


if __name__ == "__main__":
    main()
