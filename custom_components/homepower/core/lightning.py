"""Recent lightning around the home (#1429). HA-free.

Two sources, kept apart:

**Satellite.** EUMETSAT's Lightning Imager (Meteosat, over 0 degrees) sees the flashes of Europe, Africa, the Middle East and the
Atlantic. Its public map service needs no account (https://view.eumetsat.int, layer mtg_fd:li_afa, "Accumulated Flash Area"):

    .../geoserver/mtg_fd/li_afa/ows?service=WMS&request=GetCapabilities      says the newest 5-minute picture there is
    .../ows?service=WMS&request=GetMap&bbox=...&time=2027-01-02T13:45:00.000Z    that picture: clear, but where a flash lit the clouds

A time with no picture is answered with the nearest one there is, so only times the service lists are asked for, and an answer
that says it is of another time is refused. The picture asked for covers whole 5-degree squares, so it does not say where the home
is. It is the cloud that is seen lit up, not the place on the ground: good to several km.
Messages come from this source only.

**Single strikes**, as the Blitzortung integration keeps them in Home Assistant (geo_location.*), if it is installed. Blitzortung
does not allow its data in a system that warns of storms (https://www.blitzortung.org/en/contact.php), whoever it came through: they
are drawn, credited, and nothing else. Never let them into `follow`."""
from __future__ import annotations

import gzip
import io
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Any

from .meteoalarm import Point, unpack

OWS = "https://view.eumetsat.int/geoserver/mtg_fd/li_afa/ows"
SITE = "https://view.eumetsat.int"
BLITZ_SITE = "https://www.blitzortung.org"
BLITZ = "blitzortung"              # the `source` of its geo_location entities

SLOT_S = 300                       # one picture: this long
LAG_S = 600                        # a picture is there about this long after its time starts
RETRY_S = 60                       # not there yet: looked for again after this, doubling ...
RETRY_MAX_S = 600                  # ... up to this
CATCH_UP = 6                       # after a start or a break: at most this many pictures, the last half hour
KEEP_S = 7200                      # lightning is shown for two hours
OLD_S = 1800                       # no picture this new: not to be trusted to say there is no lightning
LOST_S = 7200                      # ... and after this long a message is taken down with nothing said
FRESH_S = 2 * SLOT_S               # a message starts only from a picture this close to the newest
CLEAR_S = 1800                     # none within the distance for this long: it is over
MAP_KM = 300                       # as far as the map goes
KM_MIN, KM_MAX = 1, 200            # the distance for a message
SQUARE = 5                         # degrees
PER_DEGREE = 50                    # pixels: 0.02 degrees, the satellite's own size
CELL = 3                           # pixels to a square on the map
EDGE = 70.0                        # degrees from the point below the satellite: as far as it sees
MAX_STRIKES = 1000
MAX_BYTES = 8_000_000
KEY = "event_weather_lightning"    # the message's key: sent where the weather messages go (core/routes.py)

WINDS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")
_MAP = Path(__file__).parent / "data" / "lightning_map.json.gz"


# ---------------------------------------------------------------- where things are
def offset(home: Point, lat: float, lon: float) -> tuple[float, float]:
    """(km east, km north) of the home, good to about 1 % within MAP_KM."""
    east = (lon - home[1] + 540) % 360 - 180
    return east * 111.32 * math.cos(math.radians((lat + home[0]) / 2)), (lat - home[0]) * 111.2


def km_to(home: Point, lat: float, lon: float) -> float:
    return math.hypot(*offset(home, lat, lon))


def wind(home: Point, lat: float, lon: float) -> int:
    """Which of WINDS it is in, seen from the home."""
    east, north = offset(home, lat, lon)
    return round(math.degrees(math.atan2(east, north)) / 45) % 8


def seen(home: Point) -> bool:
    """Is the home where the satellite sees?"""
    lat, lon = math.radians(home[0]), math.radians(home[1])
    return bool(math.degrees(math.acos(max(-1.0, min(1.0, math.cos(lat) * math.cos(lon))))) <= EDGE)


type Box = tuple[int, int, int, int]      # south, west, north, east


def box(home: Point) -> Box:
    """Whole squares of 5 degrees that hold all within MAP_KM."""
    high = MAP_KM / 111.2
    wide = high / math.cos(math.radians(min(80.0, abs(home[0]) + high)))

    def out(v: float, up: bool, most: int) -> int:
        return max(-most, min(most, SQUARE * (math.ceil(v / SQUARE) if up else math.floor(v / SQUARE))))
    return out(home[0] - high, False, 90), out(home[1] - wide, False, 180), out(home[0] + high, True, 90), out(home[1] + wide, True, 180)


# ---------------------------------------------------------------- the satellite's pictures
def newest_url() -> str:
    return f"{OWS}?service=WMS&version=1.3.0&request=GetCapabilities"


def picture_url(b: Box, at: float) -> str:
    south, west, north, east = b
    when = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")      # (without the .000 it is taken for another time)
    return (f"{OWS}?service=WMS&version=1.3.0&request=GetMap&layers=li_afa&styles=&crs=CRS:84&bbox={west},{south},{east},{north}"
            f"&width={(east - west) * PER_DEGREE}&height={(north - south) * PER_DEGREE}&format=image/png&transparent=true&time={when}")


def newest(raw: bytes) -> float:
    """The time of the newest picture, from the service's own list. ValueError when it does not say."""
    m = re.search(rb'<Dimension[^>]*\bname="time"[^>]*>([^<]+)<', raw)
    last = re.search(r"/\s*(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z)\s*/\s*PT5M\s*$", m[1].decode("ascii", "replace")) if m else None
    if last is None:
        raise ValueError("EUMETSAT's map service does not say which lightning pictures there are")
    return datetime.fromisoformat(last[1]).timestamp()


def other_time(warning: str | None, at: float) -> bool:
    """Does the answer's Warning header say that the picture is of another time ("99 Nearest value used: time=2027-01-02T13:45:00.000Z ...")?"""
    if "Nearest value used" not in (warning or ""):
        return False
    m = re.search(r"time=(\S+)", warning or "")
    try:
        return m is None or datetime.fromisoformat(m[1]).timestamp() != at
    except ValueError:
        return True


def due(asked: float | None, last: float | None, misses: int, now: float) -> bool:
    """Time to look for a new picture: when the next is expected, and then less and less often while it is not there."""
    if asked is None or now < asked - 60:            # (the clock was put back)
        return True
    wait = min(RETRY_MAX_S, RETRY_S * 2.0 ** (min(max(misses, 1), 10) - 1))
    return now >= max(asked + wait, 0 if misses or last is None else last + SLOT_S + LAG_S)


def to_read(last: float | None, new: float) -> list[float]:
    """The times of the pictures not read yet, the oldest first."""
    first = new - (CATCH_UP - 1) * SLOT_S
    return [t for n in range(CATCH_UP) if (t := first + n * SLOT_S) > (last or 0)]


@dataclass(frozen=True)
class Near:
    km: float
    wind: int


@dataclass(frozen=True)
class Slot:
    """What one picture shows: the nearest flash, and the squares lit up within MAP_KM (their middles)."""
    at: float
    near: Near | None
    cells: tuple[Point, ...]


def read_picture(raw: bytes, b: Box, home: Point, at: float) -> Slot:
    """Not for the event loop. ValueError when it is not the picture asked for."""
    from PIL import Image                            # (a part of Home Assistant itself)

    south, west, north, east = b
    size = ((east - west) * PER_DEGREE, (north - south) * PER_DEGREE)
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as img:
            if img.size != size:
                raise ValueError("another size")
            alpha = img.convert("RGBA").getchannel("A").tobytes()
    except (OSError, ValueError, SyntaxError) as err:
        raise ValueError("EUMETSAT sent something other than its lightning picture") from err
    near: tuple[float, float, float] | None = None
    cells: set[tuple[int, int]] = set()
    for m in re.finditer(rb"[^\x00]", alpha):
        y, x = divmod(m.start(), size[0])
        lat, lon = north - (y + 0.5) / PER_DEGREE, west + (x + 0.5) / PER_DEGREE
        km = km_to(home, lat, lon)
        if km <= MAP_KM:
            cells.add((y // CELL, x // CELL))
            if near is None or km < near[0]:
                near = (km, lat, lon)
    mid = CELL / 2
    return Slot(at, None if near is None else Near(near[0], wind(home, near[1], near[2])),
                tuple((round(north - (y * CELL + mid) / PER_DEGREE, 3), round(west + (x * CELL + mid) / PER_DEGREE, 3)) for y, x in sorted(cells)))


def latest_cells(slots: list[Slot]) -> list[list[float]]:
    """[latitude, longitude, when it was last lit up]: each square once."""
    last = {c: s.at + SLOT_S for s in sorted(slots, key=lambda s: s.at) for c in s.cells}
    return [[a, b, t] for (a, b), t in last.items()]


# ---------------------------------------------------------------- the message
@dataclass
class Told:
    """What the user was told of."""
    last: float            # when lightning was last within the distance (a picture's time)
    km: float              # the nearest said
    within: int            # the distance it was for
    text: str


type Say = tuple[str, bool]      # (message, raised); "": only taken down


def km_text(km: float) -> str:
    return f"about {max(1, round(km))} km"


def _text(s: Slot, near: Near, within: int, tz: tzinfo, closer: bool) -> str:
    a, b = (datetime.fromtimestamp(t, tz).strftime("%H:%M") for t in (s.at, s.at + SLOT_S))
    where = "over or beside your home" if near.km < 3 else f"{km_text(near.km)} to the {WINDS[near.wind]} of your home"
    return (f"Lightning {'has come closer: ' if closer else ''}{where}, seen by satellite between {a} and {b} (you asked to be told within {within} km). "
            f"{'' if near.km < 3 else 'It may be closer by now: t'}{'T' if near.km < 3 else ''}he satellite's pictures are some 10 minutes old, and good to several km. "
            "Do not rely on this for your safety.")


def follow(told: Told | None, slots: list[Slot], within: int, tz: tzinfo) -> tuple[Told | None, Say | None]:
    """(what the user has been told of now, what to say). `slots`: the satellite's, never anyone's single strikes."""
    if told is not None and told.within != within:       # another distance: judged afresh
        again, say = follow(None, slots, within, tz)
        return again, say or ("", False)
    if not slots:
        return told, None
    new = max(s.at for s in slots)
    hits = [(s, s.near) for s in slots if s.near is not None and s.near.km <= within]
    if told is None:
        fresh = [h for h in hits if h[0].at >= new - FRESH_S]
        if not fresh:
            return None, None
        s, near = min(fresh, key=lambda h: (h[1].km, -h[0].at))
        text = _text(s, near, within, tz, False)
        return Told(max(h[0].at for h in hits), near.km, within, text), (text, True)
    later = [h for h in hits if h[0].at > told.last]
    if later:
        s, near = min(later, key=lambda h: (h[1].km, -h[0].at))
        last = max(h[0].at for h in later)
        if near.km <= told.km / 2 and told.km >= 3 and s.at >= new - FRESH_S:
            text = _text(s, near, within, tz, True)
            return Told(last, near.km, within, text), (text, True)
        told = Told(last, told.km, within, told.text)
    if new - told.last >= CLEAR_S:
        return None, (f"no lightning has been seen within {within} km of your home for {CLEAR_S // 60} minutes. There may still be some.", False)
    return told, None


def stored(raw: Any) -> Told | None:
    """What was kept over a restart; None for nothing, or a damaged file."""
    try:
        t = raw["told"]
        return Told(float(t["last"]), float(t["km"]), int(t["within"]), str(t["text"]))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


# ---------------------------------------------------------------- single strikes, and the map
def strikes(states: list[dict[str, Any]], home: Point, now: float) -> list[list[float]]:
    """[latitude, longitude, when] of each strike the Blitzortung integration keeps (`states`: its entities' attributes), the newest first."""
    out = []
    for a in states:
        try:
            lat, lon = float(a["latitude"]), float(a["longitude"])
            when = a["publication_date"]
            at = (when if isinstance(when, datetime) else datetime.fromisoformat(str(when))).timestamp()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        if now - KEEP_S <= at <= now + 60 and km_to(home, lat, lon) <= MAP_KM:
            out.append([round(lat, 4), round(lon, 4), round(at)])
    return sorted(out, key=lambda s: -s[2])[:MAX_STRIKES]


def outline(home: Point) -> dict[str, Any]:
    """The coast, borders and towns around the home, in km east and north of it. Reads a file: not for the event loop."""
    with gzip.open(_MAP, "rt", encoding="utf-8") as f:
        doc = json.load(f)
    far = MAP_KM * 1.5                # (the map is a square: its corners are further than its sides)

    def near(packed: list[list[int]]) -> list[list[float]]:
        out: list[list[float]] = []
        for line in packed:
            run: list[float] = []
            was: tuple[float, float] | None = None
            for p in unpack(line):
                at = offset(home, *p)
                # a part of a line counts when its box meets the map's: a long straight one can cross it with both ends outside
                if was is not None and all(min(a, b) <= far and max(a, b) >= -far for a, b in zip(was, at, strict=True)) and abs(at[0] - was[0]) < 5000:
                    run += [round(v, 1) for v in (at if run else (*was, *at))]
                elif run:
                    out.append(run)
                    run = []
                was = at
            if run:
                out.append(run)
        return out

    places = [[name, *(round(v, 1) for v in at), rank] for name, lat, lon, rank in doc["places"] if max(map(abs, at := offset(home, lat, lon))) <= MAP_KM]
    return {"coast": near(doc["coast"]), "borders": near(doc["borders"]), "places": places}
