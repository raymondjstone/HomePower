"""Heating and hot water as storage (#413). HA-free.

A hot-water tank or a warm house stores energy as well as a battery: heated more while electricity is cheap (or paid to
import), and less while it is dearest, it buys less in the dear hours. Each water_heater or climate entity chosen in
Settings has its target temperature raised by a set amount in cheap half-hours and lowered by a set amount in the dearest
ones; otherwise the user's own target is put back. A target the user changes while HomePower has it raised or lowered is
theirs: HomePower leaves that entity alone until the next change of period."""
from __future__ import annotations

from dataclasses import dataclass
from math import floor
from statistics import median
from typing import Any

BOOST, CUT = "boost", "cut"
DEAR_OVER_MEDIAN = 1.3       # "dearest": at least this much above the coming day's middle price ...
DEAR_OVER_CHEAPEST = 1.5     # ... and well above its cheapest (a flat or two-rate day has no dearest hours)
EPS = 0.05                   # target temperatures this close are the same
OURS_TOL = 0.3               # what a device may round HomePower's target by (to its own step, or through °C/°F) and it is still ours


def tolerance(inc: float | None) -> float:
    """How far a target may read from what HomePower set and still be HomePower's (not the user's change)."""
    return max(OURS_TOL, (inc or 0.0) / 2 + 0.01)


def is_ours(current: float, held: Held, inc: float | None = None) -> bool:
    return abs(current - held.set_to) <= tolerance(inc)


def phase(price: float | None, ahead: list[float], cheap: bool | None, paid: bool, dear: bool = False) -> str | None:
    """boost (cheap or paid to import), cut (one of the dearest half-hours of the coming day, or the peak-rate hours typed
    in Settings, `dear`) or None (neither)."""
    if paid or cheap:
        return BOOST
    if dear:
        return CUT
    if price is None or len(ahead) < 4:
        return None
    mid, low = median(ahead), min(ahead)
    return CUT if price >= mid * DEAR_OVER_MEDIAN and price > low * DEAR_OVER_CHEAPEST and price > 0 else None


@dataclass
class Held:
    base: float        # the user's own target, put back afterwards
    set_to: float      # what HomePower set
    phase: str


def held_from(v: Any) -> Held | None:
    try:
        h = Held(float(v["base"]), float(v["set_to"]), str(v["phase"]))
    except (KeyError, TypeError, ValueError):
        return None
    return h if h.phase in (BOOST, CUT) and all(x == x and abs(x) < 1000 for x in (h.base, h.set_to)) else None


def sent_from(v: Any) -> tuple[float, None, Held | None] | None:
    """A target sent before a restart and not shown by then: (the target it showed, when: not known, held if it was a put-back)."""
    try:
        before = float(v["before"])
    except (KeyError, TypeError, ValueError):
        return None
    return (before, None, held_from(v.get("held"))) if abs(before) < 1000 else None


def step(current: float | None, held: Held | None, ph: str | None, skip: str | None, boost: float, cut: float,
         lo: float | None, hi: float | None, inc: float | None = None) -> tuple[float | None, Held | None, str | None]:
    """One decision for one entity: (the target to set now or None, what is held afterwards, the period to leave alone).
    `skip`: the period the user took the entity back in (left alone until the period changes). `inc`: the entity's own
    target step (a thermostat taking whole or half degrees), what is set is rounded to."""
    if current is None:
        return None, held, skip
    if skip is not None and skip == (ph or ""):
        return None, None, skip                      # the user's, until the period changes
    skip = None
    if held is not None and not is_ours(current, held, inc):
        return None, None, ph or ""                  # changed by the user meanwhile: theirs now (not put back)
    if ph is None or (ph == BOOST and boost <= 0) or (ph == CUT and cut <= 0):
        return (held.base if held is not None and abs(current - held.base) > EPS else None), None, None
    base = held.base if held is not None else current
    want = base + boost if ph == BOOST else base - cut
    if inc is not None and inc > 0:
        want = floor(want / inc + 0.5) * inc         # (halves up: round() would take 18.5 to 18 but 19.5 to 20)
    if lo is not None:
        want = max(lo, want)
    if hi is not None:
        want = min(hi, want)
    want = round(want, 1)
    if held is not None and held.phase == ph and abs(held.set_to - want) <= EPS:
        return None, held, None                      # already set (as the device rounded it)
    new = Held(base, want, ph)
    return (want if abs(current - want) > EPS else None), new, None
