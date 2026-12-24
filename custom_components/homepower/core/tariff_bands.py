"""The tariff as a smart meter's price data shows it (HA-free): each rate level, its times of day and its price (#280).

An in-home display (a Glow) or the meter's DCC data gives only the unit rate *now*; recorded over a few days it shows the
tariff: 13.58p from 23:30 and 28.86p from 07:30, say, or three levels (night, day and a peak). Each half-hour of the day
takes the price in force in its middle (DCC data reports a change a few minutes late, now and then half an hour), agreed
over the last few days it was seen, so one late report does not move a time. Half-hours with the same price join into
windows; each price is a level, cheapest first, with when it last began. A price that changes every half-hour (one that
follows the market) is not a set of times: it is said so instead."""
from __future__ import annotations

from bisect import bisect_right
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from .clock import local_at

SLOTS = 48
DAYS = 7                   # the half-hours of the last this many days are looked at
VOTES = 3                  # each half-hour's price: the most common of its newest this many readings (a tie: the newest)
MIN_SLOTS = 24             # fewer half-hours of the day seen than this: too little to show times
MAX_LEVELS = 6             # more prices than this in a day: a market-following price, not a set of times


def _hhmm(slot: int) -> str:
    return time((slot % SLOTS) // 2, 30 * (slot % 2)).strftime("%H:%M")


def _windows(slots: list[float | None], price: float) -> list[list[str]]:
    """The runs of half-hours at `price`, as [start, end] (a run through midnight is one window)."""
    on = [p == price for p in slots]
    if all(on):
        return [["00:00", "00:00"]]
    first = next(i for i in range(SLOTS) if not on[i])       # start the walk where it is not this price: runs never wrap
    out, start = [], None
    for k in range(1, SLOTS + 1):
        i = (first + k) % SLOTS
        if on[i] and start is None:
            start = i
        elif not on[i] and start is not None:
            out.append([_hhmm(start), _hhmm(i)])
            start = None
    return sorted(out, key=lambda w: w[0])


def bands(samples: list[tuple[datetime, float | None]], now: datetime, tz: tzinfo, days: int = DAYS) -> dict[str, Any] | None:
    """samples: (when, price per kWh in main units; None = unknown) in time order. None when too little was recorded."""
    vals = [(t, round(p, 4)) for t, p in samples if p is not None]
    if not vals:
        return None
    times = [t for t, _ in vals]
    today = now.astimezone(tz).date()
    seen: list[list[float]] = [[] for _ in range(SLOTS)]          # each half-hour's prices, newest first
    for back in range(days + 1):
        d: date = today - timedelta(days=back)
        for s in range(SLOTS):
            mid = local_at(d, time(s // 2, 30 * (s % 2)), tz) + timedelta(minutes=15)
            if mid > now or mid < times[0]:
                continue
            seen[s].append(vals[bisect_right(times, mid) - 1][1])
    slots: list[float | None] = []
    for got in seen:
        top = got[:VOTES]
        slots.append(max(top, key=lambda p: (top.count(p), -top.index(p))) if top else None)
    known = [p for p in slots if p is not None]
    if len(known) < MIN_SLOTS:
        return None
    prices = sorted(set(known))
    out: dict[str, Any] = {"last_change": vals[-1][0].isoformat(), "known_slots": len(known), "levels": [], "varies": len(prices) > MAX_LEVELS}
    if out["varies"]:
        return out
    for price in prices:
        # when this price last began: the newest reading at it whose reading before was another price
        began = next((vals[i][0] for i in range(len(vals) - 1, -1, -1) if vals[i][1] == price and (i == 0 or vals[i - 1][1] != price)), None)
        n = sum(1 for p in slots if p == price)
        out["levels"].append({"price": price, "windows": _windows(slots, price), "hours": n / 2,
                              "last_began": None if began is None else began.isoformat()})
    return out


def from_slots(slots: list[float | None]) -> dict[str, Any] | None:
    """Bands from a day's 48 half-hour prices given outright (a battery's rate plan as set in its app, #636), in the form
    bands() gives; None when no half-hour has a price."""
    known = [p for p in slots if p is not None]
    if not known:
        return None
    prices = sorted(set(known))
    return {"known_slots": len(known), "varies": len(prices) > MAX_LEVELS,
            "levels": [{"price": p, "windows": _windows(slots, p), "hours": known.count(p) / 2} for p in prices]}


def kept(found: Any) -> dict[str, Any] | None:
    """Bands read back from a file (#815); None for anything that is not bands."""
    try:
        for x in found["levels"]:
            if not abs(float(x["price"])) < 1e6 or not 0 <= float(x["hours"]) <= 24:
                return None
            for a, b in x["windows"]:
                time.fromisoformat(a), time.fromisoformat(b)
        return found if isinstance(found["entity"], str) else None
    except (KeyError, TypeError, ValueError):
        return None


def as_tariff(found: dict[str, Any] | None) -> dict[str, Any] | None:
    """The bands as a tariff to plan with (#612): "offpeak" (the cheapest level's price) and "cheap_windows" (its times),
    "peak" (the dearer levels' price, weighted by their hours) and, with three levels or more (Flux, Cosy), "dear" and
    "dear_windows": the dearest level in its own hours, kept out of the standard rate (#421). Main units. None while the
    price follows the market or one level alone is known (a flat tariff: the price now is the price)."""
    if not isinstance(found, dict) or found.get("varies"):
        return None
    levels = [x for x in found.get("levels") or [] if isinstance(x, dict) and isinstance(x.get("price"), (int, float))
              and not isinstance(x.get("price"), bool)]
    if len(levels) < 2:
        return None

    def wins(x: dict[str, Any]) -> list[tuple[str, str]]:
        return [(str(w[0]), str(w[1])) for w in x.get("windows") or [] if isinstance(w, (list, tuple)) and len(w) == 2]

    low = min(levels, key=lambda x: x["price"])
    dear = [x for x in levels if x is not low]
    top_level: dict[str, Any] | None = None
    if len(dear) >= 2:
        hi = max(dear, key=lambda x: x["price"])
        if wins(hi):
            top_level, dear = hi, [x for x in dear if x is not hi]
    hours = sum(float(x.get("hours") or 0) for x in dear)
    peak = sum(x["price"] * float(x.get("hours") or 0) for x in dear) / hours if hours > 0 else max(x["price"] for x in dear)
    return {"offpeak": round(float(low["price"]), 4), "cheap_windows": wins(low), "peak": round(peak, 4),
            "dear": round(float(top_level["price"]), 4) if top_level else None, "dear_windows": wins(top_level) if top_level else []}
