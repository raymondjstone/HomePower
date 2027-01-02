"""Make custom_components/homepower/core/data/postcode_sectors.json.gz: the shape and the middle of each postcode sector ("EH14 2"), for
the Power cuts tab's map (#1430).

From Ordnance Survey's Code-Point Open (Open Government Licence), the place of every postcode of Great Britain. It has no boundaries: a
sector's shape is made here of all that is nearer to one of its postcodes than to another sector's, cut off at the coast (Natural
Earth's, the same one the map draws). So an edge between two sectors is about right, not exact.

    https://osdatahub.os.uk/downloads/open/CodePointOpen        (CSV)
    pip install numpy scipy shapely                             (for this tool only)
    python tools/postcode_sectors.py codepo_gb.zip ne_10m_coastline.json"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import sys
import zipfile
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np
import shapely
from scipy.spatial import Voronoi

OUT = Path(__file__).resolve().parent.parent / "custom_components" / "homepower" / "core" / "data" / "postcode_sectors.json.gz"
TOL = 120              # metres: how far a simplified edge may be from the one found
SHORE = 700            # metres: the sea this near to a postcode is land to us, the coast being rough (and the smallest islands not in it)
LEAST = 40_000         # square metres: a smaller separate piece of a sector is left out, unless it is all there is


def wgs84(east: float, north: float) -> tuple[float, float]:
    """A National Grid place as latitude and longitude, good to some 5 m (Ordnance Survey, A Guide to Coordinate Systems in Great Britain)."""
    a, b, f0, lat0, lon0, n0, e0 = 6377563.396, 6356256.909, 0.9996012717, math.radians(49), math.radians(-2), -100000.0, 400000.0
    e2, n = 1 - b * b / (a * a), (a - b) / (a + b)
    lat, m = lat0, 0.0
    while abs(north - n0 - m) >= 0.00001:
        lat += (north - n0 - m) / (a * f0)
        d, s = lat - lat0, lat + lat0
        m = b * f0 * ((1 + n + 1.25 * n**2 + 1.25 * n**3) * d - (3 * n + 3 * n**2 + 2.625 * n**3) * math.sin(d) * math.cos(s)
                      + 1.875 * (n**2 + n**3) * math.sin(2 * d) * math.cos(2 * s) - 35 / 24 * n**3 * math.sin(3 * d) * math.cos(3 * s))
    si, ta, se = math.sin(lat), math.tan(lat), 1 / math.cos(lat)
    nu = a * f0 / math.sqrt(1 - e2 * si * si)
    rho = a * f0 * (1 - e2) / (1 - e2 * si * si) ** 1.5
    eta, de = nu / rho - 1, east - e0
    la = lat - ta / (2 * rho * nu) * de**2 + ta / (24 * rho * nu**3) * (5 + 3 * ta**2 + eta - 9 * ta**2 * eta) * de**4
    lo = lon0 + se / nu * de - se / (6 * nu**3) * (nu / rho + 2 * ta**2) * de**3 + se / (120 * nu**5) * (5 + 28 * ta**2 + 24 * ta**4) * de**5
    # from Airy's ellipsoid to WGS84's
    v = a / math.sqrt(1 - e2 * math.sin(la) ** 2)
    x, y, z = v * math.cos(la) * math.cos(lo), v * math.cos(la) * math.sin(lo), (1 - e2) * v * math.sin(la)
    k = 1 - 20.4894e-6
    rx, ry, rz = (math.radians(r / 3600) for r in (0.1502, 0.2470, 0.8421))
    x, y, z = 446.448 + k * x - rz * y + ry * z, -125.157 + rz * x + k * y - rx * z, 542.060 - ry * x + rx * y + k * z
    a, b = 6378137.0, 6356752.3142
    e2, p = 1 - b * b / (a * a), math.hypot(x, y)
    la = math.atan2(z, p * (1 - e2))
    for _ in range(6):
        la = math.atan2(z + e2 * a / math.sqrt(1 - e2 * math.sin(la) ** 2) * math.sin(la), p)
    return math.degrees(la), math.degrees(math.atan2(y, x))


def pack(ring: Any) -> list[int]:
    """Thousandths of a degree, each point as the step from the one before (meteoalarm.unpack reads it)."""
    out: list[int] = []
    lat = lon = 0
    for east, north in ring.coords[:-1]:
        a, b = wgs84(east, north)
        y, x = round(a * 1000), round(b * 1000)
        if not out or (y, x) != (lat, lon):
            out += [y - lat, x - lon]
            lat, lon = y, x
    return out


def grid(lat: float, lon: float) -> tuple[float, float]:
    """The National Grid place of a latitude and longitude: wgs84 turned round, by steps."""
    e, n = 400000 + (lon + 2) * 111320 * math.cos(math.radians(lat)), (lat - 49) * 111200 - 100000
    for _ in range(8):
        a, b = wgs84(e, n)
        e, n = e + (lon - b) * 111320 * math.cos(math.radians(lat)), n + (lat - a) * 111200
    return e, n


def land(coast: str, at: Any) -> Any:
    """Britain and its islands on the National Grid: the closed coastlines with a postcode in them, and the shore of every postcode."""
    lines = []
    for feat in json.loads(Path(coast).read_text(encoding="utf-8"))["features"]:
        g = feat["geometry"]
        for line in g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]:
            if all(49 < p[1] < 62 and -11 < p[0] < 3 for p in line):
                lines.append(shapely.LineString([grid(p[1], p[0]) for p in line]))
    rough = np.unique(at // 250, axis=0) * 250 + 125      # (one for each quarter of a km is enough)
    tree = shapely.STRtree(shapely.points(rough))
    isles = [p for p in shapely.get_parts(shapely.polygonize(lines)) if len(tree.query(p, predicate="contains"))]
    return shapely.union_all([*isles, shapely.union_all(shapely.buffer(shapely.points(rough), SHORE, quad_segs=2))])


def main(path: str, coast: str) -> None:
    spots: dict[str, list[tuple[int, int]]] = {}
    seen: dict[tuple[int, int], str] = {}
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.lower().endswith(".csv") or "/csv/" not in name.lower():
                continue
            for r in csv.reader(io.TextIOWrapper(z.open(name), encoding="utf-8")):
                p = r[0].replace(" ", "")
                if int(r[1]) < 90:                     # (90: no place is known for it)
                    spots.setdefault(sector := f"{p[:-3]} {p[-3]}", []).append(spot := (int(r[2]), int(r[3])))
                    seen.setdefault(spot, sector)
    # a sector of PO boxes, all at a place that is another sector's too, gets a middle and no shape
    nth = {name: n for n, name in enumerate(sorted(set(seen.values())))}
    at, of = np.array(list(seen), dtype=float), np.array([nth[x] for x in seen.values()])
    print(len(at), "places,", len(spots), "sectors,", len(nth), "with a shape")
    # four far away, so that every real cell is closed
    cells = Voronoi(np.vstack([at, [[-3e6, -3e6], [4e6, -3e6], [-3e6, 4e6], [4e6, 4e6]]]))
    rings = [cells.regions[i] for i in cells.point_region[:len(at)]]
    flat = np.concatenate([np.array([*r, r[0]]) for r in rings])
    own = np.repeat(np.arange(len(rings)), [len(r) + 1 for r in rings])
    polys = shapely.polygons(shapely.linearrings(cells.vertices[flat], indices=own))
    order = np.argsort(of, kind="stable")
    whole = shapely.coverage_union_all(shapely.multipolygons(polys[order], indices=of[order])[:, None], axis=1)
    print("joined")
    # simplified together, so that neighbours still share their edge; then the coast
    shapes = shapely.intersection(shapely.coverage_simplify(whole, TOL), shapely.simplify(land(coast, at), TOL / 2))
    out: dict[str, dict[str, list[Any]]] = {}
    for sector, pts in sorted(spots.items()):
        outward, digit = sector.split(" ")
        lat, lon = wgs84(median(p[0] for p in pts), median(p[1] for p in pts))
        parts = sorted((p for p in (shapely.get_parts(shapes[nth[sector]]) if sector in nth else []) if p.geom_type == "Polygon"), key=lambda p: -p.area)
        keep = [pack(r) for i, p in enumerate(parts) if i == 0 or p.area >= LEAST for r in (p.exterior, *p.interiors)]
        out.setdefault(outward, {})[digit] = [round(lat * 1000), round(lon * 1000), *(r for r in keep if len(r) >= 6)]
    doc = {"source": "Contains OS data (c) Crown copyright and database right 2026; contains Royal Mail data (c) Royal Mail copyright and database right 2026; "
                     "contains National Statistics data (c) Crown copyright and database right 2026. Code-Point Open, Open Government Licence v3.0. "
                     "Shapes made from it by HomePower; coast: Natural Earth", "sectors": out}
    OUT.write_bytes(gzip.compress(json.dumps(doc, separators=(",", ":")).encode(), 9, mtime=0))
    bare = [f"{o} {d}" for o, ds in out.items() for d, v in ds.items() if len(v) < 3]
    print(f"{sum(map(len, out.values()))} sectors of {len(out)} districts, {OUT.stat().st_size / 1000:.0f} kB; with no shape: {len(bare)} {bare[:20]}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
