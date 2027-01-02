"""Free electricity sessions (#1442): hours the supplier gives what is used beyond the usual for nothing. HA-free.

The batteries charge at full power while one runs, and the charge bought before it stops short so that there is room: no lower than
what the house is likely to take from the batteries until then, and their own minimum."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

AHEAD = timedelta(hours=24)
LEAST_PCT = 3                # room of less than this is not worth holding a charge back for


@dataclass(frozen=True, slots=True)
class Battery:
    capacity_wh: float
    charge_w: float
    floor_pct: float         # never told to stop below this ...
    full_pct: float = 100    # ... and it fills to here
    one_way: float = 0.95    # of what it draws, this much is stored


def coming(windows: list[tuple[datetime, datetime]], now: datetime) -> tuple[datetime, datetime] | None:
    """The session under way, else the next one that starts within a day."""
    return min((w for w in windows if w[1] > now and w[0] - now <= AHEAD), default=None, key=lambda w: w[0])


def ceilings(batteries: dict[str, Battery], start: datetime, end: datetime, use_wh: float, spare_w: float | None) -> dict[str, int]:
    """How full each battery may be charged before the session, in %: only those that are to stop short. `use_wh`: what the house is
    likely to take from them all between that charge and the session. `spare_w`: what they may draw together (the import limit
    less the house); None: no limit."""
    whole, power = sum(b.capacity_wh for b in batteries.values()), sum(b.charge_w for b in batteries.values())
    if whole <= 0 or power <= 0:
        return {}
    part = 1.0 if spare_w is None else min(1.0, max(0.0, spare_w) / power)
    hours, out = (end.timestamp() - start.timestamp()) / 3600, {}
    for did, b in batteries.items():
        if b.capacity_wh <= 0:
            continue
        gains = 100 * b.charge_w * part * hours * b.one_way / b.capacity_wh
        uses = 100 * max(0.0, use_wh) / whole
        pct = int(max(b.floor_pct + uses, b.full_pct - gains + uses))
        if pct <= b.full_pct - LEAST_PCT:
            out[did] = pct
    return out
