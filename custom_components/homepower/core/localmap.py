"""The maps of the Lightning and Power cuts tabs: places in km from the home, and the coast, borders and towns around it from a file
HomePower brings (data/lightning_map.json.gz, made by tools/lightning_map.py), so no map service is asked. HA-free."""
from __future__ import annotations

import gzip
import json
import math
from pathlib import Path
from typing import Any

from .meteoalarm import Point, unpack

FINE_KM = 260          # further out than this a line is kept more roughly: it is only seen on a map of a large area ...
ROUGH_KM = 1.5         # ... its points at least this far apart
_MAP = Path(__file__).parent / "data" / "lightning_map.json.gz"


def offset(home: Point, lat: float, lon: float) -> tuple[float, float]:
    """(km east, km north) of the home, good to about 1 % within 300 km."""
    east = (lon - home[1] + 540) % 360 - 180
    return east * 111.32 * math.cos(math.radians((lat + home[0]) / 2)), (lat - home[0]) * 111.2


def km_to(home: Point, lat: float, lon: float) -> float:
    return math.hypot(*offset(home, lat, lon))


def outline(home: Point, reach: float, towns: float | None = None) -> dict[str, Any]:
    """The coast, borders and towns within `reach` km east, west, north and south of a place (towns within `towns`, when given),
    in km from it. Reads a file: not for
    the event loop."""
    with gzip.open(_MAP, "rt", encoding="utf-8") as f:
        doc = json.load(f)

    def near(packed: list[list[int]]) -> list[list[float]]:
        out: list[list[float]] = []
        for line in packed:
            run: list[float] = []
            was: tuple[float, float] | None = None
            for p in unpack(line):
                at = offset(home, *p)
                # a part of a line counts when its box meets the map's: a long straight one can cross it with both ends outside
                if was is not None and all(min(a, b) <= reach and max(a, b) >= -reach for a, b in zip(was, at, strict=True)) and abs(at[0] - was[0]) < 5000:
                    if run and max(map(abs, at)) > FINE_KM and math.dist(at, run[-2:]) < ROUGH_KM:
                        continue
                    run += [round(v, 1) for v in (at if run else (*was, *at))]
                elif run:
                    out.append(run)
                    run = []
                was = at
            if run:
                out.append(run)
        return out

    places = [[name, *(round(v, 1) for v in at), rank] for name, lat, lon, rank in doc["places"] if max(map(abs, at := offset(home, lat, lon))) <= (towns or reach)]
    return {"coast": near(doc["coast"]), "borders": near(doc["borders"]), "places": places}
