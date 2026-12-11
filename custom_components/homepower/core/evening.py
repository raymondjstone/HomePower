"""The evening preview (#412): one message at a chosen time saying what HomePower plans to do overnight and tomorrow.
Built from the plan calendar's events (core/plan_calendar.py) and the goals' charging plan. HA-free."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .plan_calendar import CHEAP, EVENT, PlanEvent

MAX_ITEMS = 8            # a phone notification is short: the first this many planned periods


def _hm(t: datetime, now: datetime) -> str:
    """HH:MM, with the weekday when it is not today."""
    return t.strftime("%H:%M") if t.date() == now.date() else t.strftime("%a %H:%M")


def plan_cost(allocs: list[dict[str, Any]], to_main: Any) -> float | None:
    """What the planned grid charging is expected to cost: each planned half-hour's power x its length x its price."""
    total, any_priced = 0.0, False
    for a in allocs:
        try:
            start, end = datetime.fromisoformat(str(a["start"])), datetime.fromisoformat(str(a["end"]))
            kwh = float(a["power_w"]) / 1000 * (end - start).total_seconds() / 3600
            price = a.get("price")
        except (KeyError, TypeError, ValueError):
            continue
        if price is None or kwh <= 0:
            continue
        total += kwh * to_main(float(price))
        any_priced = True
    return round(total, 2) if any_priced else None


def preview_text(events: list[PlanEvent], now: datetime, until: datetime, *, soc: float | None, solar_kwh: float | None,
                 cost: float | None, currency: str) -> str:
    """The message. Events from now to `until`; the cheap periods and grid events first, then each battery's."""
    ahead = [e for e in events if e.end > now and e.start < until]
    cheap = [e for e in ahead if e.summary == CHEAP]
    grid = [e for e in ahead if e.summary == EVENT]
    own = [e for e in ahead if e.summary not in (CHEAP, EVENT)]
    parts = ["Tonight and tomorrow:"]
    if soc is not None:
        parts.append(f"the batteries are at {soc:.0f}% now.")
    if cheap:
        parts.append("Cheap rate " + ", ".join(f"{_hm(e.start, now)}-{_hm(e.end, now)}" for e in cheap[:3]) + ".")
    for e in grid[:2]:
        parts.append(f"Grid event {_hm(e.start, now)}-{_hm(e.end, now)}: the batteries cover the house.")
    for e in own[:MAX_ITEMS]:
        parts.append(f"{e.summary} {_hm(e.start, now)}-{_hm(e.end, now)}.")
    if len(own) > MAX_ITEMS:
        parts.append(f"(and {len(own) - MAX_ITEMS} more on the Plan tab)")
    if not own:
        parts.append("Nothing planned for the batteries: they run on their own settings.")
    if cost is not None and cost > 0:
        parts.append(f"Planned grid charging: about {currency}{cost:.2f}.")
    if solar_kwh is not None:
        parts.append(f"Solar forecast for tomorrow: about {solar_kwh:.1f} kWh.")
    return " ".join(parts)
