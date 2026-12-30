"""Keeping stored energy for dearer hours, with the sun to come in it (HA-free): what the forecast says will fill the batteries
again need not be kept, and what would find no room in them is best used before it comes (core/dayplan.py knows prices and the
usual use only, and holds a battery that the next sun fills anyway).

Worked out backwards, half-hour by half-hour: what each further kWh in the batteries is worth from there on, best first. Before a
half-hour that is what it can do there (run what the sun leaves of the house's use) together with what it is worth afterwards.
The sun stored in a half-hour takes the best places, so each kWh already there is worth that much less, and what no longer fits in
the batteries is worth nothing. Then forwards from what is stored now, to see what is used where.

It decides only whether to hold. Selling stays with the day plan: with the sun in it, that sold no better and with twice the
commands. All stored energy is counted as it comes out again (the losses are off already)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

from .dayplan import DEFAULT_LOAD_W, MIN_CHUNK_WH, ROUND_TRIP, DayPlan, PlanSlot
from .rates import Slot

Worth = list[tuple[float, float]]        # (value per kWh, Wh), best first: what the batteries' next Wh are worth
SAME = 1e-9                              # values this close are the same: the earlier use comes first

GRID = "grid"      # the grid fills the batteries at the cheapest price, whatever the sun does: only the sun before that matters
REST = "rest"      # it adds what the sun is not expected to bring (a goal that uses the forecast)
NONE = "none"      # nothing buys for them


def _cut(worth: Worth, skip: float, size: float) -> Worth:
    """The part of `worth` from `skip` Wh on, `size` Wh of it."""
    out: Worth = []
    for value, wh in worth:
        gone = min(skip, wh)
        skip, wh = skip - gone, min(wh - gone, size)
        if wh > 0:
            out.append((value, wh))
            size -= wh
    return out


def plan_hold(now: datetime, import_slots: list[Slot], usage_wh: Callable[[datetime, float], float | None],
              sun_wh: Callable[[datetime, float], float], budget_wh: float, capacity_wh: float, charge_max_w: float, wear: float = 0.0,
              horizon_h: float = 24.0, discharge_max_w: float | None = None, round_trip: float = ROUND_TRIP, refill: str = GRID) -> DayPlan | None:
    """As dayplan.plan_day without any export, and: `sun_wh`: the solar expected in the hours from a time on; `capacity_wh`: what
    the batteries give from full; `charge_max_w`: how fast those that take solar charge; `refill`: GRID, REST or NONE."""
    house_cap_w = float("inf") if discharge_max_w is None else max(0.0, discharge_max_w)
    now_u = now.astimezone(timezone.utc)
    ahead = sorted((s for s in import_slots if s.end > now_u and s.start < now_u + timedelta(hours=horizon_h)), key=lambda s: s.start)
    if len(ahead) < 2:
        return None
    cheapest = min(ahead, key=lambda s: (s.price, s.start))
    bought = max(0.0, cheapest.price) / round_trip + max(0.0, wear)   # what a use must be worth: a stored kWh bought at the cheapest price
    budget, size = max(0.0, budget_wh), max(capacity_wh, budget_wh, 0.0)
    plan = DayPlan(until=ahead[-1].end if refill == NONE else max(cheapest.start, now_u), budget_wh=budget, threshold=bought, sell_above=bought, horizon_h=horizon_h)
    if refill == GRID:
        ahead = ahead[:ahead.index(cheapest)]
    if not ahead:
        return plan

    suns: list[float] = []                                            # what is stored of the sun in each half-hour
    for s in ahead:
        lo = max(s.start, now_u)
        hours = (s.end - lo).total_seconds() / 3600
        local = lo.astimezone(now.tzinfo) if now.tzinfo else lo
        load = usage_wh(local, hours)
        load = DEFAULT_LOAD_W * hours if load is None or load != load or load < 0 else load
        sun = max(0.0, sun_wh(local, hours))
        plan.slots.append(PlanSlot(lo, s.end, s.price, None, max(0.0, load - sun)))
        suns.append(min(max(0.0, sun - load), max(0.0, charge_max_w) * hours) * round_trip)
    can = [min(p.load_wh, house_cap_w * p.hours) for p in plan.slots]

    worth: Worth = [(bought, size)]                                   # what is left at the end saves buying it
    after: list[Worth] = []                                           # the same once each half-hour is over (last one first)
    for p, sun, wh, s in zip(reversed(plan.slots), reversed(suns), reversed(can), reversed(ahead)):
        after.append(worth)
        worth = _cut(sorted([*worth, (p.import_price, wh)], key=lambda x: -x[0]), sun, size)
        if refill == REST and s is cheapest:                          # nothing is worth more than that before it: it can be bought here
            worth = [(min(v, bought), w) for v, w in worth]
    after.reverse()

    have, kept = budget, 0.0
    for i, p in enumerate(plan.slots):
        have += suns[i]
        better = sum(w for v, w in after[i] if v > p.import_price + SAME)
        p.house_wh = min(can[i], max(0.0, have - better))
        have = min(size, have - p.house_wh)
        if i == 0:
            kept = have
    # as in the day plan: read as shares of the current half-hour, and held only for something planned later
    later = can[0] > 0 and kept >= MIN_CHUNK_WH and sum(p.house_wh for p in plan.slots[1:]) >= MIN_CHUNK_WH
    plan.hold_now, plan.hold_on = (later and plan.slots[0].house_wh < share * can[0] for share in (0.5, 0.75))
    plan.slots = [p for p in plan.slots if p.start < (plan.until or p.end)] or plan.slots[:1]
    return plan
