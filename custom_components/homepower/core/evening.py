"""The evening preview (#412): one message at a chosen time saying what HomePower plans to do overnight and tomorrow.
Built from the plan calendar's events (core/plan_calendar.py) and the goals' charging plan. HA-free."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from .plan_calendar import CHEAP, EVENT, PlanEvent

MAX_ITEMS = 8            # a phone notification is short: the first this many planned periods


def _hm(t: datetime, now: datetime) -> str:
    """HH:MM in `now`'s time zone, with the weekday when it is not today. (The cheap half-hours come in UTC: read as they are,
    the cheap rate was given an hour early all summer, #901.)"""
    if t.tzinfo is not None and now.tzinfo is not None:
        t = t.astimezone(now.tzinfo)
    return t.strftime("%H:%M") if t.date() == now.date() else t.strftime("%a %H:%M")


def plan_cost(allocs: list[dict[str, Any]]) -> float | None:
    """What the planned grid charging is expected to cost: each planned half-hour's power x its length x its price (main units). Two goals
    planning the same battery's half-hour are one charge, at the larger power: that is what the battery is sent (#728)."""
    planned: dict[Any, list[tuple[datetime, datetime, float, Any]]] = {}
    for a in allocs:
        try:
            start, end = datetime.fromisoformat(str(a["start"])), datetime.fromisoformat(str(a["end"]))
            row = (start, end, float(a["power_w"]), None if a.get("price") is None else float(a["price"]))
        except (KeyError, TypeError, ValueError):
            continue
        if row[3] is not None and end > start and row[2] > 0:
            planned.setdefault(a.get("device_id"), []).append(row)
    total, any_priced = 0.0, bool(planned)
    for rows in planned.values():
        edges = sorted({t for r in rows for t in r[:2]})
        for lo, hi in zip(edges, edges[1:]):
            on = [r for r in rows if r[0] <= lo and r[1] >= hi]
            if on:
                top = max(on, key=lambda r: r[2])
                total += top[2] / 1000 * (hi - lo).total_seconds() / 3600 * top[3]
    return round(total, 2) if any_priced else None


def refill_cost(allocs: list[dict[str, Any]], now: datetime, use_wh: Callable[[float], float | None], batteries: list[tuple[float, float, float]],
                share: float, kept: float) -> float | None:
    """What it adds to the planned charging that the house runs from the batteries until it begins (#931): the plan at 18:00 buys
    only what is missing at 18:00, the night charge was up to seven times that. `use_wh`: the house's usual use over the coming
    hours. `batteries`: (stored above the lowest charge, above the target, both Wh; capacity) of those a goal fills, `share` their part of
    all the batteries, `kept` what is kept going in, and again coming out. None: the use is not known yet. 0 where charging is under way."""
    planned = [(datetime.fromisoformat(str(a["start"])), float(a["price"])) for a in allocs if a.get("price") is not None]
    if not planned or min(planned)[0] <= now:
        return 0.0
    used = use_wh((min(planned)[0] - now).total_seconds() / 3600)
    if used is None:
        return None
    total = sum(cap for _, _, cap in batteries)
    wh = sum(max(0.0, min(used / kept * share * cap / total, stored) - over) for stored, over, cap in batteries) if total > 0 else 0.0
    return wh / 1000 / kept * min(p for _, p in planned)


def _joined(events: list[PlanEvent]) -> list[tuple[str, datetime, datetime]]:
    """(what, start, end) of each planned period; one straight after another that says the same (a charge whose last half-hour
    is at a lower power, which the message does not give) is one (#837)."""
    out: list[tuple[str, datetime, datetime]] = []
    last: dict[str, int] = {}
    for e in events:
        i = last.get(e.summary)
        if i is not None and e.start <= out[i][2]:
            out[i] = (e.summary, out[i][1], max(out[i][2], e.end))
        else:
            last[e.summary] = len(out)
            out.append((e.summary, e.start, e.end))
    return out


def preview_text(events: list[PlanEvent], now: datetime, until: datetime, *, soc: float | None, solar_kwh: float | None,
                 cost: float | None, currency: str, not_reading: int = 0, before: float | None = 0.0,
                 told: bool = True, idle: str = "") -> str:
    """The message. Events from now to `until`; the cheap periods and grid events first, then each battery's. `not_reading`:
    how many batteries gave no reading (the level is of the others, #552). `before`: refill_cost. `told`: is any battery
    told what to do (not all monitor-only)? `idle`: why nothing is sent now (paused, a test run), said at the end (#1241)."""
    if cost is not None and before:
        cost += before
    more = (" for what is missing now; what the house uses before then comes on top" if before is None
            else ", with what the house usually uses before it" if before else "")
    ahead = [e for e in events if e.end > now and e.start < until]
    cheap = [e for e in ahead if e.summary == CHEAP]
    grid = [e for e in ahead if e.summary == EVENT]
    own = _joined([e for e in ahead if e.summary not in (CHEAP, EVENT)])
    parts = ["Tonight and tomorrow:"]
    if soc is not None:
        parts.append(f"the batteries are at {soc:.0f}% now"
                     + (f" ({not_reading} {'battery' if not_reading == 1 else 'batteries'} not reading)." if not_reading > 0 else "."))
    if cheap:
        parts.append("Cheap rate " + ", ".join(f"{_hm(e.start, now)}-{_hm(e.end, now)}" for e in cheap[:3]) + ".")
    for e in grid[:2]:
        parts.append(f"Grid event {_hm(e.start, now)}-{_hm(e.end, now)}" + (": the batteries cover the house." if told else "."))
    for what, start, end in own[:MAX_ITEMS]:
        parts.append(f"{what} {_hm(start, now)}-{_hm(end, now)}.")
    if len(own) > MAX_ITEMS:
        parts.append(f"(and {len(own) - MAX_ITEMS} more on the Plan tab)")
    if not own:
        parts.append("Nothing planned for the batteries: they run on their own settings.")
    if cost is not None and cost >= 0.005:
        parts.append(f"Planned grid charging: about {currency}{cost:.2f}{more}.")
    elif cost is not None and cost <= -0.005:      # prices below zero: the charging is paid for, said so (never "£-0.50")
        parts.append(f"Planned grid charging: about {currency}{-cost:.2f} paid to you{more}, the prices being below zero.")
    if solar_kwh is not None:
        parts.append(f"Solar forecast for tomorrow: about {solar_kwh:.1f} kWh.")
    if idle and (own or grid):
        parts.append(f"{idle}: none of this is sent to the batteries.")
    return " ".join(parts)
