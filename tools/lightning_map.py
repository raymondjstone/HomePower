"""Make custom_components/homepower/core/data/lightning_map.json.gz: the outline the Lightning tab's map is drawn on (#1429).

Coastlines, borders and towns of the world from Natural Earth (public domain, https://www.naturalearthdata.com), cut down to about
a third of a kilometre. Made from three GeoJSON files of https://github.com/nvkelso/natural-earth-vector/tree/master/geojson, in this order:

    python tools/lightning_map.py ne_10m_coastline.json ne_10m_admin_0_boundary_lines_land.json ne_10m_populated_places_simple.json"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent / "custom_components" / "homepower"
sys.path.insert(0, str(ROOT))

from core.meteoalarm import simplify  # noqa: E402

TOL = 0.003            # degrees of latitude: about 330 m
SOUTH = -60.0          # Antarctica is left out
OUT = ROOT / "core" / "data" / "lightning_map.json.gz"


def pack(line: list[list[float]]) -> list[int]:
    """Thousandths of a degree, each point as the step from the one before (meteoalarm.unpack reads it)."""
    pts = [(p[1], p[0]) for p in line]
    kept = simplify(pts, TOL)
    if kept[-1] != pts[-1]:
        kept.append(pts[-1])                 # (simplify takes a ring and leaves its end to the start: a line needs its own)
    out: list[int] = []
    lat = lon = 0
    for a, b in kept:
        y, x = round(a * 1000), round(b * 1000)
        if not out or (y, x) != (lat, lon):
            out += [y - lat, x - lon]
            lat, lon = y, x
    return out


def lines(path: str) -> list[list[int]]:
    out = []
    for feat in json.loads(Path(path).read_text(encoding="utf-8"))["features"]:
        g = feat["geometry"]
        for line in g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]:
            if max(p[1] for p in line) > SOUTH and len(packed := pack(line)) >= 4:
                out.append(packed)
    return out


def places(path: str) -> list[list[Any]]:
    """[name, latitude, longitude, rank], the biggest (rank 0) first."""
    rows = [f["properties"] for f in json.loads(Path(path).read_text(encoding="utf-8"))["features"]]
    return [[p["name"], round(p["latitude"], 2), round(p["longitude"], 2), p["scalerank"]]
            for p in sorted(rows, key=lambda p: (p["scalerank"], -p["pop_max"], p["name"])) if p["latitude"] > SOUTH]


def main(coast: str, borders: str, towns: str) -> None:
    doc = {"source": "Natural Earth (public domain), simplified by HomePower", "coast": lines(coast), "borders": lines(borders), "places": places(towns)}
    OUT.write_bytes(gzip.compress(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0))
    print(f"{len(doc['coast'])} coastlines, {len(doc['borders'])} borders, {len(doc['places'])} places, {OUT.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main(*sys.argv[1:4])
