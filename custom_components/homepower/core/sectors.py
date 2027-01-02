"""The postcode sectors of Great Britain ("EH14 2"): where each is and its shape, for the Power cuts tab's map (#1430), from a file HomePower
brings (data/postcode_sectors.json.gz, made by tools/postcode_sectors.py), so no postcode is looked up online. HA-free."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from .meteoalarm import Point, unpack
from .powercuts import central

type Sectors = dict[str, dict[str, list[Any]]]
_SECTORS = Path(__file__).parent / "data" / "postcode_sectors.json.gz"


def read() -> Sectors:
    """Every postcode sector, {"EH14": {"2": [latitude, longitude, ring, ring...]}}: its middle in thousandths, and its shape's rings (one
    inside another is a hole) as meteoalarm.unpack reads them; none for a sector of PO boxes (tools/postcode_sectors.py). Reads a file:
    not for the event loop."""
    with gzip.open(_SECTORS, "rt", encoding="utf-8") as f:
        got: Sectors = json.load(f)["sectors"]
    return got


def of_cut(sectors: list[str], areas: list[str], known: Sectors) -> list[str]:
    """The sectors a cut is in: those listed, and all of a district of which no more is said."""
    good = [s for s in sectors if s[-1:] in known.get(s[:-2], {})]
    told = {s[:-2] for s in good}
    return good + [f"{a} {d}" for a in areas if a not in told for d in known.get(a, {})]


def middle(sectors: list[str], known: Sectors) -> list[float] | None:
    """About where these sectors are, to a few km."""
    return central(*((known[s[:-2]][s[-1]][0] / 1000, known[s[:-2]][s[-1]][1] / 1000) for s in sectors))


def rings(sector: str, known: Sectors) -> list[list[Point]]:
    return [unpack(r) for r in known[sector[:-2]][sector[-1]][2:]]
