"""Good time to use power (#414): whether now is one of the cheap half-hours, one of the greener ones, or while solar is
spare, and when the next cheap period starts, for any automation to use. HA-free."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from .clock import later

GREEN_SHARE = 1 / 3          # "greener": in the lowest third of the coming day's carbon intensity
SURPLUS_W = 300.0            # solar counted as spare: exporting at least this much (or solar above the house's use by it)


def _quarter(t: datetime) -> datetime:
    return t.replace(minute=t.minute // 15 * 15, second=0, microsecond=0)


def next_cheap(now: datetime, cheap_at: Callable[[datetime], bool | None], hours: int = 24) -> datetime | None:
    """The start of the next cheap period after now (one running now: the one after it). None when none is known in the
    coming `hours`."""
    t, before = _quarter(now), now                # (quarter-hours: some countries' prices change on them, #805)
    was = cheap_at(now)
    for _ in range(hours * 4 + 1):               # (one more: hours that begin after the quarter asked in)
        t = later(t, timedelta(minutes=15))      # (real time: on the wall clock a clock change gave an hour that never happens)
        c = cheap_at(t)
        if c and not was:                        # to the minute: cheap hours can begin off the quarter (#721)
            return next((x for m in range(14, 0, -1) if (x := later(t, timedelta(minutes=-m))) > before and cheap_at(x)), t)
        was, before = c, t
    return None


def green_now(intensity_at: Callable[[datetime], float | None], now: datetime) -> bool | None:
    """Is the grid's carbon intensity now in the lowest third of the coming 24 hours? None without a forecast."""
    here = intensity_at(now)
    if here is None:
        return None
    t = now.replace(minute=0 if now.minute < 30 else 30, second=0, microsecond=0)
    ahead = [v for i in range(48) if (v := intensity_at(later(t, timedelta(minutes=30 * i)))) is not None]
    if len(ahead) < 8:
        return None
    ahead.sort()
    return here <= ahead[max(0, int(len(ahead) * GREEN_SHARE) - 1)]


def surplus(grid_w: float | None, solar_w: float | None, house_w: float | None, battery_out_w: float = 0.0) -> bool | None:
    """Spare solar: exporting, or solar above the house's use (going into the batteries, which a load could use instead:
    with batteries that keep the grid at 0, nothing is ever exported). None when nothing tells. `battery_out_w`: what the
    batteries are discharging now: export that is theirs (paid export at a peak) is not spare solar (#610)."""
    known = []
    if grid_w is not None:
        known.append(-grid_w - max(0.0, battery_out_w) >= SURPLUS_W)
    if solar_w is not None and house_w is not None:
        known.append(solar_w - house_w >= SURPLUS_W)
    return any(known) if known else None
