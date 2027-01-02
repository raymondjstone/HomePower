"""Official weather warnings, as the national weather services publish them through MeteoAlarm (#1358). HA-free.

MeteoAlarm (EUMETNET) has one feed for each of 39 countries, the UK's being the Met Office's warnings:

    JSON   https://feeds.meteoalarm.org/api/v1/warnings/feeds-united-kingdom       every warning in full
    Atom   https://feeds.meteoalarm.org/feeds/meteoalarm-legacy-atom-germany       one short entry for each place; each
           warning's full text (CAP, XML) is at the entry's link

The JSON is read, except where it is too long to read every hour (Country.short: 6 to 40 MB): there the short one is, with the
full text of the warnings for the home only. The short ones leave out what starts later than tomorrow, which the tab says (#1362).

Where a warning holds is given in one of two ways, by country: drawn as a shape (the UK, Norway, Switzerland...) or as regions
named by code (Germany, France, Spain...), whose shapes MeteoAlarm publishes apart (data/meteoalarm_regions.json.gz, made by
tools/meteoalarm_regions.py). So the home's latitude and longitude, looked for here and sent nowhere, are all that is needed.

Each list is turned into the same rows, one for each warning:

    id, refs (the warnings it takes the place of), updated, level (2 yellow, 3 orange, 4 red), type (MeteoAlarm's number, 0: not
    said), event, headline, description, instruction, impacts, sender, web, sent / onset / expires (UTC, ISO), where (names),
    areas ([{codes: ["EMMA_ID:DE157"], shapes: [[[lat, lon], ...]]}]), height (holds at some heights only), link (its full text)

A list that is not what MeteoAlarm usually sends raises ValueError: read as "no warnings" it would say all is well. (An empty
list is a usual one: there are none.)

Use of the warnings: terms equal to CC BY 4.0, and with them the service that issued each, its time of issue, a link to
www.meteoalarm.org and the note about delays are shown (https://meteoalarm.org/en/live/page/terms-and-conditions)."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Any

from .powercuts import read_json

type Row = dict[str, Any]
type Point = tuple[float, float]           # latitude, longitude

HOST = "https://feeds.meteoalarm.org"
SITE = "https://meteoalarm.org"
AUTO_S = 3600          # by itself: at most once an hour ...
NOTIFY_S = 1800        # ... or every half hour with messages on: a warning an hour late may come after the storm
MANUAL_S = 60          # the Refresh button: at most once a minute, however the last list was asked for
OLD_S = 2 * AUTO_S + 600      # a list older than this has missed two looks: not to be trusted to say there is no warning
MAX_BYTES = 40_000_000        # a feed longer than this is not read on a small computer
DETAILS = 12           # the full text of at most this many of the home's warnings (a short feed)
ALL_SHOWN = 100
WHERE_SHOWN = 15
TEXT_LEN = 6000
EDGE_KM = 1.0          # this close to a shape's edge counts as in it: shapes are drawn roughly, and kept here to about a kilometre
COAST_KM = 25.0        # a home in no region belongs to the nearest one within this (an island or a harbour the shapes leave out)
SHAPE_TOL = 0.003      # a warning's shape is kept to about 300 m


@dataclass(frozen=True)
class Country:
    name: str
    slug: str
    box: tuple[float, float, float, float] | None = None      # south, west, north, east: where no region shapes say what is in it
    short: bool = False                                       # its full list is too long: the short one is read


COUNTRIES: dict[str, Country] = {
    "AD": Country("Andorra", "andorra", (42.4, 1.4, 42.7, 1.8)),
    "AT": Country("Austria", "austria"),
    "BE": Country("Belgium", "belgium"),
    "BA": Country("Bosnia and Herzegovina", "bosnia-herzegovina"),
    "BG": Country("Bulgaria", "bulgaria"),
    "HR": Country("Croatia", "croatia"),
    "CY": Country("Cyprus", "cyprus"),
    "CZ": Country("Czechia", "czechia"),
    "DK": Country("Denmark", "denmark"),
    "EE": Country("Estonia", "estonia", (57.4, 21.5, 59.9, 28.3)),
    "FI": Country("Finland", "finland"),
    "FR": Country("France", "france"),
    "DE": Country("Germany", "germany", short=True),
    "GR": Country("Greece", "greece"),
    "HU": Country("Hungary", "hungary"),
    "IS": Country("Iceland", "iceland"),
    "IE": Country("Ireland", "ireland"),
    "IL": Country("Israel", "israel", (29.4, 34.2, 33.5, 35.95), short=True),
    "IT": Country("Italy", "italy"),
    "LV": Country("Latvia", "latvia"),
    "LT": Country("Lithuania", "lithuania"),
    "LU": Country("Luxembourg", "luxembourg", (49.4, 5.7, 50.2, 6.6)),
    "MT": Country("Malta", "malta"),
    "MD": Country("Moldova", "moldova"),
    "ME": Country("Montenegro", "montenegro"),
    "NL": Country("Netherlands", "netherlands", short=True),
    "MK": Country("North Macedonia", "republic-of-north-macedonia"),
    "NO": Country("Norway", "norway", (57.8, 4.0, 81.0, 35.0)),
    "PL": Country("Poland", "poland"),
    "PT": Country("Portugal", "portugal"),
    "RO": Country("Romania", "romania"),
    "RS": Country("Serbia", "serbia"),
    "SK": Country("Slovakia", "slovakia"),
    "SI": Country("Slovenia", "slovenia"),
    "ES": Country("Spain", "spain"),
    "SE": Country("Sweden", "sweden", (55.2, 10.8, 69.2, 24.3)),
    "CH": Country("Switzerland", "switzerland", (45.7, 5.8, 47.9, 10.6), short=True),
    "UA": Country("Ukraine", "ukraine", (44.2, 22.1, 52.5, 40.3)),
    "UK": Country("United Kingdom", "united-kingdom", (49.8, -8.7, 61.0, 1.9)),
}
COUNTRY_NAMES = {k: c.name for k, c in COUNTRIES.items()}        # as Settings lists them

LEVELS = {2: "yellow", 3: "orange", 4: "red"}
TYPES = {1: "wind", 2: "snow and ice", 3: "thunderstorms", 4: "fog", 5: "high temperatures", 6: "low temperatures", 7: "coastal conditions",
         8: "forest fire", 9: "avalanches", 10: "rain", 12: "flooding", 13: "rain and flooding"}
LINES_DOWN = frozenset({1, 2, 3, 7, 10, 12, 13})      # those that can cut the power: not heat, cold, fog, fire or avalanches
_TYPE_WORDS = {"wind": 1, "snow-ice": 2, "thunderstorm": 3, "fog": 4, "high-temperature": 5, "low-temperature": 6, "coastalevent": 7,
               "forest-fire": 8, "forestfire": 8, "avalanches": 9, "rain": 10, "flooding": 12, "rain-flood": 13}      # in a short feed's titles
_COLOURS = {"green": 1, "yellow": 2, "orange": 3, "red": 4}
_SEVERITY = {"extreme": 4, "severe": 3}


def level_word(level: int, country: str) -> str:
    """The Met Office calls MeteoAlarm's orange amber."""
    return "amber" if country == "UK" and level == 3 else LEVELS.get(level, "yellow")


def url(country: str) -> str:
    c = COUNTRIES[country]
    return f"{HOST}/feeds/meteoalarm-legacy-atom-{c.slug}" if c.short else f"{HOST}/api/v1/warnings/feeds-{c.slug}"


# ---------------------------------------------------------------- where the home is
def place(v: Any) -> Point:
    """'55.9, -3.3' -> (55.9, -3.3), and so is '55,9; -3,3'. ValueError for anything but a latitude and a longitude."""
    text = str(v or "").strip()
    if re.fullmatch(r"[^.,]*\d,\d+[^.,\d]*[; ][^.,]*\d,\d+[^.,\d]*", text):      # decimal commas, with something else between the two
        text = text.replace(",", ".")
    m = re.fullmatch(r"\(?\s*([+-]?\d{1,2}(?:\.\d+)?)°?\s*([NS])?\s*[,; ]\s*([+-]?\d{1,3}(?:\.\d+)?)°?\s*([EW])?\s*\)?", text, re.IGNORECASE | re.ASCII)
    if m is None:
        raise ValueError(f"'{text[:40]}' is not a latitude and longitude (they look like 55.92, -3.30: on a map's page, right-click the home)")
    lat = float(m[1]) * (-1 if (m[2] or "").upper() == "S" else 1)
    lon = float(m[3]) * (-1 if (m[4] or "").upper() == "W" else 1)
    if abs(lat) > 90 or abs(lon) > 180:
        raise ValueError(f"'{text[:40]}' is not on the map: a latitude is -90 to 90 and a longitude -180 to 180")
    return lat, lon


def place_text(v: Any) -> str:
    lat, lon = place(v)
    return f"{lat:g}, {lon:g}"


def away_km(shapes: Iterable[Iterable[Any]], at: Point) -> float:
    """How far a place is from a shape (its rings; one inside another is a hole), in km: 0 inside."""
    lat, lon = at
    wide, inside, best = math.cos(math.radians(lat)) * 111.32, False, math.inf
    for ring in shapes:
        pts = [((p[1] - lon) * wide, (p[0] - lat) * 111.2) for p in ring]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1], strict=True):
            if (y1 > 0) != (y2 > 0) and x1 - y1 * (x2 - x1) / (y2 - y1) > 0:
                inside = not inside
            dx, dy = x2 - x1, y2 - y1
            t = max(0.0, min(1.0, -(x1 * dx + y1 * dy) / ((dx * dx + dy * dy) or 1.0)))
            best = min(best, math.hypot(x1 + t * dx, y1 + t * dy))
    return 0.0 if inside else best


def simplify(ring: list[Point], tol: float) -> list[Point]:
    """The ring with the points left out that lie within `tol` degrees (of latitude) of the line without them."""
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 5:
        return ring
    wide = math.cos(math.radians(ring[0][0]))
    xy = [(p[1] * wide, p[0]) for p in ring]
    far = max(range(len(xy)), key=lambda i: math.dist(xy[0], xy[i]))      # a ring has no ends: it is halved first
    xy.append(xy[0])
    keep, todo = {0, far}, [(0, far), (far, len(xy) - 1)]
    while todo:
        a, b = todo.pop()
        (ax, ay), (bx, by) = xy[a], xy[b]
        dx, dy = bx - ax, by - ay
        size = dx * dx + dy * dy
        worst, at = tol, 0
        for i in range(a + 1, b):
            px, py = xy[i][0] - ax, xy[i][1] - ay
            t = max(0.0, min(1.0, (px * dx + py * dy) / size)) if size else 0.0
            if (off := math.hypot(px - t * dx, py - t * dy)) > worst:
                worst, at = off, i
        if at:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [ring[i] for i in sorted(keep)]


@dataclass(frozen=True)
class Home:
    at: Point
    codes: frozenset[str] = frozenset()      # of the regions it is in, each in every way feeds write it: "EMMA_ID:DE157", "NUTS3:..."
    regions: tuple[str, ...] = ()            # their names
    outside: bool = False                    # not in the country at all


_REGIONS = Path(__file__).parent / "data" / "meteoalarm_regions.json.gz"


def unpack(flat: list[int]) -> list[Point]:
    """A ring as the region file keeps it: thousandths of a degree, each point as the step from the one before."""
    out, lat, lon = [], 0, 0
    for a, b in zip(flat[::2], flat[1::2], strict=True):
        lat, lon = lat + a, lon + b
        out.append((lat / 1000, lon / 1000))
    return out


def find_home(country: str, at: Point) -> Home:
    """The regions of the country the home is in (near an edge: both sides'). Reads a file: not for the event loop."""
    with gzip.open(_REGIONS, "rt", encoding="utf-8") as f:
        regions = json.load(f)["regions"].get(country)
    if not regions:
        south, west, north, east = COUNTRIES[country].box or (-90, -180, 90, 180)
        return Home(at, outside=not (south <= at[0] <= north and west <= at[1] <= east))
    away = []
    for name, codes, packed in regions:
        rings = [unpack(r) for r in packed]
        lats = [p[0] for r in rings for p in r]
        # (a small region, a city's district, is kept more finely: a whole kilometre would take in all those around it)
        edge = min(EDGE_KM, max(0.15, (max(lats) - min(lats)) * 111.2 / 20))
        away.append((away_km(rings, at), edge, name, codes))
    nearest = min(a for a, *_ in away)
    hit = [(name, codes) for a, edge, name, codes in away if a <= edge or a == nearest <= COAST_KM]
    names = dict.fromkeys(n for n, _ in hit if n != COUNTRIES[country].name)       # (Portugal's are all called Portugal)
    return Home(at, frozenset(c for _, codes in hit for c in codes), tuple(names), not hit)


# ---------------------------------------------------------------- reading the lists
def _when(v: Any) -> str | None:
    """A time as UTC in ISO form; None for none."""
    try:
        at = datetime.fromisoformat(str(v or "").strip())
    except ValueError:
        return None
    if not 2000 <= at.year < 2100:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")


def _text(v: Any, most: int = TEXT_LEN) -> str:
    """A text with its line breaks, without stray spaces."""
    t = re.sub(r"[^\S\n]+", " ", str(v or "").replace("\r\n", "\n").replace("\r", "\n"))
    t = re.sub(r" ?\n ?", "\n", re.sub(r"\n\s*\n\s*", "\n\n", t)).strip()
    return t if len(t) <= most else t[:most - 1].rsplit(" ", 1)[0] + "…"


def _dicts(v: Any) -> list[dict[str, Any]]:
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, dict)]


def _ring(text: str) -> list[Point]:
    """'55.1,-3.2 55.3,-3.1 ...' as points."""
    pts = [(float(a), float(b)) for a, b in (p.split(",") for p in text.split())]
    return [(round(a, 3), round(b, 3)) for a, b in simplify(pts, SHAPE_TOL)]


def _circle(text: str) -> list[Point]:
    """'55.1,-3.2 20' (a centre and km) as a ring."""
    centre, km = text.split()
    lat, lon = (float(x) for x in centre.split(","))
    r, wide = float(km) / 111.2, math.cos(math.radians(lat)) or 1.0
    return [(round(lat + r * math.sin(n * math.pi / 12), 3), round(lon + r * math.cos(n * math.pi / 12) / wide, 3)) for n in range(24)]


def _area(a: dict[str, Any]) -> dict[str, Any]:
    def texts(k: str) -> list[str]:
        v = a.get(k)
        return [str(x) for x in (v if isinstance(v, list) else [v]) if x]
    return {"codes": sorted({f"{g.get('valueName')}:{g.get('value')}" for g in _dicts(a.get("geocode"))}),
            # (one too small or thin to have three corners left is a line or a point: kept, as with no place at all it would hold everywhere, #1359)
            "shapes": [r for r in (*map(_ring, texts("polygon")), *map(_circle, texts("circle"))) if r]}


def _part_height(a: dict[str, Any]) -> bool:
    """Does it hold at some heights only? (Some countries send feet and others metres, so it is said without the figure.)"""
    def num(k: str) -> float | None:
        try:
            return float(a[k])
        except (KeyError, TypeError, ValueError):
            return None
    low, high = num("altitude"), num("ceiling")
    return (low or 0) > 0 or high is not None and high < 3000


def _said_in(infos: list[dict[str, Any]], language: str) -> list[dict[str, Any]]:
    """A warning's texts in the home's language where there are, else in English, else in whatever it is written in."""
    want = str(language or "en").lower()
    want = {"nb": "no", "nn": "no"}.get(want.split("-")[0], want)
    has = [str(i.get("language") or "").lower() for i in infos]
    for like in (want, want.split("-")[0], "en"):
        for h in sorted(has, key=lambda x: x != like):       # (sr before sr-Latn for sr)
            if h == like or h.split("-")[0] == like:
                return [i for i, x in zip(infos, has, strict=True) if x == h]
    return [i for i, x in zip(infos, has, strict=True) if x == has[0]]


def _replaces(alert: dict[str, Any]) -> list[str]:
    """The ids of the warnings it takes the place of ("sender,id,time sender,id,time")."""
    ids = (r.rsplit(",", 2) for r in str(alert.get("references") or "").split())
    return sorted({p[1] for p in ids if len(p) == 3} - {str(alert.get("identifier"))})


def _rows(alert: dict[str, Any], language: str) -> list[Row]:
    """One warning as rows: one, but for a warning given for several times apart."""
    out: list[Row] = []
    infos = _dicts(alert.get("info"))
    for i in _said_in(infos, language) if infos else []:
        params = [(str(p.get("valueName")), str(p.get("value") or "")) for p in _dicts(i.get("parameter"))]
        named = dict(params)
        said = re.match(r"\s*(\d+)", named.get("awareness_level", ""))
        kind = re.match(r"\s*(\d{1,3})(?!\d)", named.get("awareness_type", ""))      # (a longer one is no type, and may be too big to save, #1365)
        areas = _dicts(i.get("area"))
        web = str(i.get("web") or "").strip()
        out.append({
            "id": str(alert["identifier"]), "refs": _replaces(alert), "updated": alert.get("msgType") == "Update",
            # (no level given: never below yellow, so it is not left out)
            "level": min(4, int(said[1])) if said else _SEVERITY.get(str(i.get("severity")).lower(), 2), "type": int(kind[1]) if kind else 0,
            "event": _text(i.get("event"), 200), "headline": _text(i.get("headline"), 400), "description": _text(i.get("description")),
            "instruction": _text(i.get("instruction")), "impacts": [_text(v, 300) for k, v in params if k == "impacts" and v][:12],
            "sender": _text(i.get("senderName"), 120), "web": web if re.match(r"https?://", web) else "",
            "sent": _when(alert.get("sent")), "onset": _when(i.get("onset") or i.get("effective") or alert.get("sent")), "expires": _when(i.get("expires")),
            "where": [n for n in dict.fromkeys(_text(a.get("areaDesc"), 400) for a in areas) if n],
            "areas": [_area(a) for a in areas], "height": bool(areas) and all(map(_part_height, areas)), "link": str(alert.get("link") or "")})
    return out


def _gathered(alerts: list[dict[str, Any]], language: str, now: float) -> tuple[list[Row], int]:
    """(the warnings that stand, how many could not be read). Left out: tests, those another has taken the place of, those that
    are over, and "green" ones, which say that there is no warning."""
    rows: dict[tuple[Any, ...], Row] = {}
    gone: set[str] = set()
    bad = 0
    for alert in alerts:
        try:
            if alert.get("status") != "Actual":
                continue
            got = _rows(alert, language) if alert.get("msgType") in ("Alert", "Update") else []
            if alert.get("msgType") in ("Update", "Cancel"):      # (after it was read: one that cannot be replaces nothing, #1360)
                gone.update(_replaces(alert))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            bad += 1
            continue
        for r in got:
            if r["level"] < 2 or over(r, now):
                continue
            # one warning sent once for each of its places (Austria, and every short feed): one row with all of them
            same = rows.setdefault((r["id"], r["level"], r["type"], r["onset"], r["expires"]), r)
            if same is not r:
                same["where"] += [n for n in r["where"] if n not in same["where"]]
                same["areas"] += r["areas"]
    return [r for r in rows.values() if r["id"] not in gone], bad


def _named(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml(raw: bytes, root: str) -> ET.Element:
    el = ET.fromstring(raw)
    if _named(el.tag) != root:
        raise ValueError(f"not a list of warnings: <{_named(el.tag)}>")
    return el


def _pairs(el: ET.Element) -> dict[str, str]:
    return {_named(x.tag): (x.text or "").strip() for x in el}


def _entry(el: ET.Element) -> dict[str, Any]:
    """An entry of a short feed in the form of a whole warning: its level and type are only in its title."""
    got = _pairs(el)
    title = re.match(r"(\w+) (\S+) Warning issued", got.get("title", ""))
    if title is None or title[1].lower() not in _COLOURS:
        raise ValueError("an entry that is not a warning")
    codes = [_pairs(x) for x in el if _named(x.tag) == "geocode"]
    link = next((x.get("href", "") for x in el if x.get("type") == "application/cap+xml"), "")
    return {"identifier": got["identifier"], "status": got.get("status"), "msgType": got.get("message_type"), "sent": got.get("sent"),
            "link": link if link.startswith(f"{HOST}/api/v1/warnings/") else "",
            "info": {"language": "en", "event": got.get("event"), "onset": got.get("onset"), "expires": got.get("expires"),
                     "parameter": [{"valueName": "awareness_level", "value": str(_COLOURS[title[1].lower()])},
                                   {"valueName": "awareness_type", "value": str(_TYPE_WORDS.get(title[2].lower(), 0))}],
                     "area": {"areaDesc": got.get("areaDesc"), "geocode": codes, "polygon": got.get("polygon")}}}


def parse(country: str, raw: bytes, language: str, now: float) -> tuple[list[Row], int]:
    """(the country's warnings that stand, how many could not be read); ValueError when it is not a list of them."""
    alerts: list[dict[str, Any]] = []
    lost = 0
    try:
        if COUNTRIES[country].short:
            for el in _xml(raw, "feed"):
                if _named(el.tag) != "entry":
                    continue
                try:
                    alerts.append(_entry(el))
                except (KeyError, ValueError):
                    lost += 1
        else:
            doc = read_json(raw)
            listed = doc.get("warnings") if isinstance(doc, dict) else None
            if not isinstance(listed, list):
                raise ValueError("no list of warnings")
            alerts = [w["alert"] for w in listed if isinstance(w, dict) and isinstance(w.get("alert"), dict)]
            lost = len(listed) - len(alerts)
        rows, bad = _gathered(alerts, language, now)
        if lost + bad and lost + bad == lost + len(alerts):
            raise ValueError("not one of them can be read")
    except (ValueError, RecursionError, ET.ParseError) as err:
        raise ValueError(f"MeteoAlarm sent something other than its list of warnings for {COUNTRIES[country].name}") from err
    return rows, lost + bad


FULL = ("refs", "updated", "event", "headline", "description", "instruction", "impacts", "sender", "web", "height")


def with_text(row: Row, raw: bytes, language: str) -> Row:
    """A short feed's warning with what its full text (CAP) says, in the home's language."""
    def tree(el: ET.Element) -> Any:
        if not len(el):
            return (el.text or "").strip()
        out: dict[str, Any] = {}
        for x in el:
            out.setdefault(_named(x.tag), []).append(tree(x))
        return {k: v if k in ("info", "area", "parameter", "geocode", "polygon", "circle") else v[0] for k, v in out.items()}
    full = _rows(tree(_xml(raw, "alert")), language)
    best = next((f for f in full if f["onset"] == row["onset"]), full[0])
    return {**row, **{k: best[k] for k in FULL}}


# ---------------------------------------------------------------- what it means for the home
def stamp(at: str | None, none: float) -> float:
    return datetime.fromisoformat(at).timestamp() if at else none


def over(row: Row, now: float) -> bool:
    return stamp(row["expires"], math.inf) <= now


def begun(row: Row, now: float) -> bool:
    return stamp(row["onset"], -math.inf) <= now


def covers(row: Row, home: Home) -> bool:
    """Does the warning hold at the home? One that names no place at all is taken to hold everywhere."""
    if not any(a["codes"] or a["shapes"] for a in row["areas"]):
        return True
    return any(any(away_km([s], home.at) <= EDGE_KM for s in a["shapes"]) if a["shapes"] else not home.codes.isdisjoint(a["codes"]) for a in row["areas"])


def for_home(rows: list[Row], home: Home) -> list[Row]:
    return [] if home.outside else [r for r in rows if covers(r, home)]


def together(mine: list[Row]) -> list[Row]:
    """The home's warnings with those that say the same thing made one: a service that issues one for each district gives a home
    at the edge of two the same warning twice. The others' ids go in its refs, so it is known by any of them (follow)."""
    out: dict[tuple[Any, ...], Row] = {}
    for r in mine:
        same = out.setdefault(tuple(r[k] for k in ("level", "type", "onset", "expires", "event", "headline", "description", "sender")), {**r})
        if same["id"] != r["id"]:
            same["refs"] = sorted({*same["refs"], *r["refs"], r["id"]})
            same["where"] = list(dict.fromkeys([*same["where"], *r["where"]]))
    return list(out.values())


def in_order(rows: list[Row], now: float) -> list[Row]:
    """Those in force first, the highest first; then those to come, the soonest first."""
    return sorted(rows, key=lambda r: (not begun(r, now), -r["level"] if begun(r, now) else stamp(r["onset"], 0.0), -r["level"], r["expires"] or "~"))


def status(mine: list[Row], now: float) -> str:
    return "clear" if not mine else "now" if any(begun(r, now) for r in mine) else "ahead"


def wait_s(last: float | None, now: float, gap: float) -> float:
    """Seconds until the list may be asked for again, `gap` after the last time. A time still to come (the clock was put
    back) holds nothing up."""
    return 0.0 if last is None or last > now else max(0.0, last + gap - now)


_ROW = {"id", "refs", "updated", "level", "type", "event", "headline", "description", "instruction", "impacts", "sender", "web", "sent", "onset",
        "expires", "where", "areas", "height", "link"}


def stored(raw: Any) -> tuple[dict[str, dict[str, Any]], dict[str, Told]]:
    """What was kept over a restart: ({country: {asked, received, error, unread, rows}}, what the user was told of). Anything
    damaged is left out."""
    lists: dict[str, dict[str, Any]] = {}
    kept = raw if isinstance(raw, dict) else {}
    for country, r in kept["lists"].items() if isinstance(kept.get("lists"), dict) else []:
        if country not in COUNTRIES or not isinstance(r, dict) or not isinstance(r.get("asked"), (int, float)):
            continue
        rows = r.get("rows")
        ok = isinstance(r.get("received"), (int, float)) and isinstance(rows, list) and all(isinstance(x, dict) and _ROW <= set(x) for x in rows)
        lists[country] = {"asked": float(r["asked"]), "received": float(r["received"]) if ok else None, "error": str(r.get("error") or ""),
                          "unread": int(r["unread"]) if ok and isinstance(r.get("unread"), int) else 0, "rows": rows if ok else []}
    told: dict[str, Told] = {}
    for key, t in kept["told"].items() if isinstance(kept.get("told"), dict) else []:
        try:
            told[str(key)] = Told(str(t["id"]), int(t["level"]), int(t["type"]), float(t["onset"]), float(t["expires"]), str(t["sender"]))
        except (KeyError, TypeError, ValueError):
            continue
    return lists, told


# ---------------------------------------------------------------- telling the user, and following a warning as it is updated
MOVED_S = 1800.0       # a start or an end that moves by less than this is not said again
ENDING_S = 3600.0      # one that goes this close to its end has run its course: nothing to say
KEY = "event_weather_"      # (a message's key, core/routes.py)
_NEVER = 4e9           # the end of a warning with none given


@dataclass
class Told:
    """A warning the user was told of, as it was told: what a later version of it is held against."""
    id: str
    level: int
    type: int
    onset: float
    expires: float
    sender: str = ""


@dataclass
class News:
    """What to say now: (key, message, raised). A message "" only takes the notification down."""
    say: list[tuple[str, str, bool]] = field(default_factory=list)
    standing: list[tuple[str, str]] = field(default_factory=list)      # (key, message) of those told before, with nothing new to say
    log: list[str] = field(default_factory=list)        # for the event log: without the service's words, which can name the place


def _times(onset: float, expires: float, tz: tzinfo) -> str:
    def at(t: float) -> str:
        return f"{datetime.fromtimestamp(t, tz):%H:%M %a %d-%m-%Y}"       # (the day always: a message can be held overnight)
    return f"from {at(onset)}" + (f" to {at(expires)}" if expires < _NEVER else "")


def _what(t: Told, country: str, tz: tzinfo) -> str:
    return f"{level_word(t.level, country)} weather warning{f' for {TYPES[t.type]}' if t.type in TYPES else ''}, {_times(t.onset, t.expires, tz)}"


def _changes(was: Told, now_is: Told, country: str, now: float, tz: tzinfo) -> list[str]:
    """What is different in a way that matters to the home, in words: [] when nothing is."""
    def at(t: float) -> str:
        return f"{datetime.fromtimestamp(t, tz):%H:%M %a %d-%m-%Y}" if t < _NEVER else "further notice"
    out = []
    if was.level != now_is.level:
        out.append(f"now {level_word(now_is.level, country)}, was {level_word(was.level, country)}")
    if was.type != now_is.type:
        out.append(f"now for {TYPES.get(now_is.type, 'other weather')}, was for {TYPES.get(was.type, 'other weather')}")
    # (one that has begun has begun: many feeds move the start of each version to the time it was written)
    if abs(was.onset - now_is.onset) >= MOVED_S and max(was.onset, now_is.onset) > now:
        out.append(f"starts {at(now_is.onset)}, was {at(was.onset)}")
    if abs(was.expires - now_is.expires) >= MOVED_S:
        out.append(f"until {at(now_is.expires)}, was {at(was.expires)}")
    return out


def _claims(told: dict[str, Told], mine: list[Row], new: list[Told], ids: set[str]) -> dict[int, str]:
    """{which of `mine`: the key it was told under}. A warning goes on as the same one under its own id, as the one that says it
    takes another's place, or (some services issue each version anew, and a version between two looks is never seen) as the
    one of the same type for some of the same hours once the old one is gone from the list."""
    pairs = []
    for n, (row, t) in enumerate(zip(mine, new, strict=True)):
        for key, was in told.items():
            rank = (0 if was.id == t.id else 1 if was.id in row["refs"]
                    else 2 if was.id not in ids and was.type == t.type and was.onset < t.expires and t.onset < was.expires else None)
            if rank is not None:
                pairs.append((rank, was.type != t.type, abs(was.onset - t.onset) + abs(was.expires - t.expires), was.level != t.level, n, key))
    out: dict[int, str] = {}
    used: set[str] = set()
    for *_, n, key in sorted(pairs):
        if n not in out and key not in used:
            out[n] = key
            used.add(key)
    return out


def _covered(was: Told, others: list[Told], now: float) -> bool:
    """Does another warning for the home say as much, for all that is left of this one's hours? Then its going changes nothing (#1369)."""
    return any(t.type == was.type and t.level >= was.level and t.onset < max(was.onset, now) + MOVED_S and t.expires > was.expires - MOVED_S
               for t in others)


def follow(told: dict[str, Told], mine: list[Row], ids: set[str], country: str, least: int, now: float, tz: tzinfo, moved: bool = False,
           unsure: bool = False) -> News:
    """What to tell the user of the warnings for the home (`mine`; `ids`: of every one in the list), given what they were told:
    `told` is brought up to date. A new one from the level `least` up; one already told of only when its level, type or hours
    have really changed (whatever its level now), in place of the last message; and one that is withdrawn before its time.
    `moved`: the home's place was changed, so those no longer for it are not withdrawn, only not ours any more.
    `unsure`: some of the list could not be read, so one missing from it may be there all the same: it stands until its end (#1360)."""
    news = News()
    new = [Told(r["id"], r["level"], r["type"], stamp(r["onset"], now), stamp(r["expires"], _NEVER), r["sender"]) for r in mine]
    claimed = _claims(told, mine, new, ids)
    for n, (row, t) in enumerate(zip(mine, new, strict=True)):
        words = (row["headline"] or row["event"]).rstrip(". \n")
        by = ", ".join(x for x in (row["sender"], f"issued {datetime.fromtimestamp(stamp(row['sent'], now), tz):%H:%M %d-%m-%Y}" if row["sent"] else "") if x)
        what = _what(t, country, tz)
        text = f"{what[0].upper()}{what[1:]}{f': {words}' if words else ''}.{f' ({by})' if by else ''}"
        if n in claimed:
            was = told[claimed[n]]
            if diff := _changes(was, t, country, now, tz):
                news.say.append((claimed[n], f"Weather warning updated: {'; '.join(diff)}. {text}", True))
                news.log.append(f"Weather warning updated: {'; '.join(diff)}")
                told[claimed[n]] = t
            else:
                was.id = t.id                # (the figures stay those told: small changes add up to one worth telling)
                news.standing.append((claimed[n], text))
        elif t.level >= least:
            tag, k = hashlib.sha1(t.id.encode(), usedforsecurity=False).hexdigest()[:10], 1
            while (key := f"{KEY}{tag}{f'_{k}' if k > 1 else ''}") in told:      # (one id, two warnings: each its own message)
                k += 1
            told[key] = t
            news.say.append((key, text, True))
            news.log.append(f"{what[0].upper()}{what[1:]}")
            claimed[n] = key
    merged = {ref for r in mine for ref in r["refs"]}
    for key in [k for k in told if k not in claimed.values()]:
        was = told[key]
        if unsure and not moved and was.id not in ids and was.id not in merged and was.expires > now:
            continue
        del told[key]
        # (merged: into one that has been told of above)
        if moved or was.expires - now <= ENDING_S or was.id in merged or _covered(was, [told[k] for k in claimed.values()], now):
            news.say.append((key, "", False))
            continue
        what = _what(was, country, tz)
        news.say.append((key, f"the {what}, no longer applies to your home: it was withdrawn or changed{f' ({was.sender})' if was.sender else ''}.", False))
        news.log.append(f"No longer in force for the home: {what}")
    return news
