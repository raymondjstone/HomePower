"""Make custom_components/homepower/core/data/meteoalarm_regions.json.gz: the shapes of the regions weather warnings name by code (#1358).

MeteoAlarm publishes them for those who show its warnings (https://gitlab.com/meteoalarm-pm-group/documents): about 30 MB, and a
list of the other codes the same regions go by. Here they are cut down to what finding the home's region needs: shapes to
about a kilometre, in thousandths of a degree. Run it again when MeteoAlarm publishes a new pair (its file names carry the date):

    python tools/meteoalarm_regions.py MeteoAlarm_Geocodes_2026_11_13.json MeteoAlarm_Geocodes-Aliases_2026_11_13.csv"""
from __future__ import annotations

import csv
import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "custom_components" / "homepower"
sys.path.insert(0, str(ROOT))

from core.meteoalarm import COUNTRIES, simplify  # noqa: E402

TOL = 0.008            # degrees of latitude: about 900 m
OUT = ROOT / "core" / "data" / "meteoalarm_regions.json.gz"


def pack(ring: list[list[float]]) -> list[int]:
    """Thousandths of a degree, each point as the step from the one before (meteoalarm.unpack reads it)."""
    out: list[int] = []
    lat = lon = 0
    size = max(max(p[i] for p in ring) - min(p[i] for p in ring) for i in (0, 1))       # (a small one, a city's district, more finely)
    for a, b in simplify([(p[1], p[0]) for p in ring], min(TOL, size / 25)):
        y, x = round(a * 1000), round(b * 1000)
        if out and (y, x) == (lat, lon):
            continue
        out += [y - lat, x - lon]
        lat, lon = y, x
    return out


def main(shapes: str, aliases: str) -> None:
    other: dict[str, list[str]] = {}
    with open(aliases, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            other.setdefault(r["CODE"], []).append(f"{r['ALIAS_TYPE']}:{r['ALIAS_CODE']}")
    regions: dict[str, list[list[object]]] = {}
    for feat in json.loads(Path(shapes).read_text(encoding="utf-8"))["features"]:
        p, g = feat["properties"], feat["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        rings = [packed for poly in polys for ring in poly if len(packed := pack(ring)) >= 6]
        if not rings:
            raise SystemExit(f"{p['code']} {p['name']} has no shape left")
        if p["country"] not in COUNTRIES:
            raise SystemExit(f"{p['country']} is not in meteoalarm.COUNTRIES")
        regions.setdefault(p["country"], []).append([p["name"], [f"EMMA_ID:{p['code']}", *sorted(set(other.get(p["code"], [])))], rings])
    doc = {"source": f"MeteoAlarm (EUMETNET), CC BY 4.0, simplified by HomePower from {Path(shapes).name}", "regions": dict(sorted(regions.items()))}
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_bytes(gzip.compress(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0))
    print(f"{sum(map(len, regions.values()))} regions of {len(regions)} countries, {OUT.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main(*sys.argv[1:])
