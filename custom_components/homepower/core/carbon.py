"""Carbon intensity of the grid (HA-free): read a forecast, and rank charging half-hours by price and carbon together.

The forecast comes from an entity whose attributes list {from/start, to/end, intensity/forecast/value} slots (a carbon
intensity integration), or from National Grid ESO's free carbon intensity API for Great Britain (the national forecast: no
account, no key, and nothing about the home is sent). Values are gCO2/kWh."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

from .rates import SLOT, Slot, _dt, _first, _missing_ends, cheapest_first

API = "https://api.carbonintensity.org.uk/intensity/{start}/fw48h"
_LISTS = ("data", "forecast", "forecasts", "intensities", "rates", "today", "tomorrow")
_START = ("from", "start", "valid_from", "period_start", "datetime", "time")
_END = ("to", "end", "valid_to", "period_end")
_VALUE = ("forecast", "intensity", "carbon_intensity", "value", "actual")
MAX_G = 2000.0          # gCO2/kWh: no grid is anywhere near this; above it is damaged data


def api_url(now: datetime) -> str:
    """National Grid ESO's 48-hour national forecast from the current half-hour."""
    t = now.astimezone(timezone.utc)
    t = t.replace(minute=t.minute // 30 * 30, second=0, microsecond=0)
    return API.format(start=t.strftime("%Y-%m-%dT%H:%MZ"))


def _value(it: dict[str, Any]) -> float | None:
    v = _first(it, _VALUE)
    if isinstance(v, dict):                     # the ESO API: "intensity": {"forecast": 180, "actual": 175, "index": "moderate"}
        v = _first(v, ("forecast", "actual"))
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        f = float(v)
    except (ValueError, OverflowError):
        return None
    return f if f == f and 0 <= f <= MAX_G else None


def parse_carbon(attrs: dict[str, Any] | None, tz: tzinfo | None = None) -> list[Slot]:
    """Carbon slots (Slot.price holds gCO2/kWh), sorted. Understands the ESO API reply and the common attribute shapes."""
    out: list[Slot] = []
    for key in _LISTS:
        items = (attrs or {}).get(key)
        ends = _missing_ends(items, tz, _START, _END) if isinstance(items, list) else {}
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict):
                continue
            s, e, v = _dt(_first(it, _START), tz), _dt(_first(it, _END), tz), _value(it)
            if s is None or v is None:
                continue
            e = e if e is not None and e > s else ends.get(s, s + SLOT)
            out.append(Slot(s.astimezone(timezone.utc), e.astimezone(timezone.utc), v))
    seen: set[datetime] = set()
    uniq = []
    for sl in sorted(out, key=lambda x: x.start):
        if sl.start not in seen:                 # the same slot listed twice (today and the whole forecast): kept once
            seen.add(sl.start)
            uniq.append(sl)
    return uniq


def carbon_at(slots: list[Slot]) -> Callable[[datetime], float | None]:
    """A lookup: the intensity at a moment, None where the forecast does not reach."""
    def at(t: datetime) -> float | None:
        for s in slots:
            if s.start <= t < s.end:
                return s.price
        return None
    return at


def rank(slots: list[Slot], carbon: Callable[[datetime], float | None] | None, weight: float) -> Callable[[Slot], tuple[Any, ...]]:
    """How to order `slots` for charging: cheapest first at weight 0, greenest first at 1, a blend between. Price and carbon
    are each scaled to 0-1 across these slots; a slot the carbon forecast does not reach counts as average carbon."""
    w = max(0.0, min(1.0, weight))
    if carbon is None or w <= 0 or not slots:
        return cheapest_first(slots)
    def g_of(s: Slot) -> float | None:
        return carbon(s.start + (s.end - s.start) / 2)       # (a slot clipped to start now is looked up by its own middle)

    known = [g for s in slots if (g := g_of(s)) is not None]
    if not known:
        return cheapest_first(slots)
    p_lo, p_hi = min(s.price for s in slots), max(s.price for s in slots)
    g_lo, g_hi, g_mid = min(known), max(known), sum(known) / len(known)

    def scaled(v: float, lo: float, hi: float) -> float:
        return (v - lo) / (hi - lo) if hi > lo else 0.0

    def key(s: Slot) -> tuple[Any, ...]:
        g = g_of(s)
        score = (1 - w) * scaled(s.price, p_lo, p_hi) + w * scaled(g_mid if g is None else g, g_lo, g_hi)
        return (round(score, 9), s.price, s.start)
    return key


def greenest_window(slots: list[Slot], now: datetime, hours: float = 24.0) -> Slot | None:
    """The lowest-carbon half-hour from now on (for the panel)."""
    ahead = [s for s in slots if s.end > now and s.start < now + timedelta(hours=hours)]
    return min(ahead, key=lambda s: (s.price, s.start)) if ahead else None
