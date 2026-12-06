"""Goal planner: reach a target charge by a deadline using the cheapest price slots."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from math import isfinite

from .grid import split_power
from .rates import Slot

MIN_POWER_W = 50
MIN_REMAINING_WH = 25     # a need smaller than this is met: it is not worth a command, and in a short clipped slot it would become a huge power
SPREAD_MARGIN = 1.1       # spread charging (#286) plans for this much more than is needed, so it ends a little before its half-hours do


@dataclass(frozen=True, slots=True)
class Need:
    device_id: str
    soc: float
    capacity_wh: int
    max_charge_w: int
    target_soc: float
    fixed_rate: bool = False   # the battery picks its own charge rate (cannot be set): it is either charging flat out or not
    efficiency: float | None = None   # this battery's charging efficiency (None = use the default)


@dataclass(frozen=True, slots=True)
class Alloc:
    device_id: str
    start: datetime
    end: datetime
    power_w: int
    price: float
    goal: str = ""      # the goal it is planned for: two goals on one battery may plan the same half-hour (#313)


def adjust_target_for_forecast(target: int, forecast_kwh: float | None, capacity_kwh: float,
                               share: float = 0.5, floor: int = 20) -> int:
    """Charge less from the grid when tomorrow's solar will refill the battery anyway.

    `share` is the fraction of the forecast generation expected to end up in the battery.
    """
    if forecast_kwh is None or not isfinite(forecast_kwh) or forecast_kwh <= 0 or capacity_kwh <= 0:   # nan / inf: no forecast
        return target
    reduction = forecast_kwh * share / capacity_kwh * 100
    return int(max(min(floor, target), round(target - reduction)))


def plan_charge(now: datetime, deadline: datetime, needs: list[Need], slots: list[Slot],
                ceiling_w: int | None = None, efficiency: float = 0.92,
                key: Callable[[Slot], tuple[Any, ...]] | None = None, spread: bool = False) -> tuple[list[Alloc], dict[str, float]]:
    """Fill the cheapest slots first (or in the order `key` gives: core/carbon.rank blends in the grid's carbon). Returns
    (allocations, unmet energy in Wh per device).

    When the batteries share a house limit, the most efficient one takes the cheapest slots. If that leaves a battery short of its
    target that a fair split would have reached, the energy is shared out in proportion to what each still needs instead.

    `spread` (Settings, #286): among half-hours at the same price a battery whose power can be set charges at the lowest
    power that still gets there (with SPREAD_MARGIN), over all of them, rather than flat out in the first few: the same cost,
    less heat and conversion loss, and less time sitting full. Each cycle plans again from what is left, so it keeps up."""
    if spread:
        # spread may never cost more or reach less than charging flat out (#301): under a house limit, batteries spread thin
        # over every cheap slot can leave no room there for a fixed-rate battery's whole power, which then charges dearer
        flat = plan_charge(now, deadline, needs, slots, ceiling_w, efficiency, key)
        even = _plan(now, deadline, needs, slots, ceiling_w, efficiency, share=False, key=key, spread=True)
        if (sum(even[1].values()) > sum(flat[1].values()) + MIN_REMAINING_WH
                or _unit_price(even[0]) > _unit_price(flat[0]) * 1.001 + 1e-9):
            return flat
        return even
    plan = _plan(now, deadline, needs, slots, ceiling_w, efficiency, share=False, key=key)
    if plan[1] and ceiling_w is not None and len(needs) > 1:
        fair = _plan(now, deadline, needs, slots, ceiling_w, efficiency, share=True, key=key)
        if sum(fair[1].values()) < sum(plan[1].values()) - 1:
            return fair
    return plan


def _unit_price(allocs: list[Alloc]) -> float:
    """What the energy of a plan costs on average (0 with none)."""
    wh = sum(a.power_w * (a.end - a.start).total_seconds() for a in allocs)
    return sum(a.power_w * (a.end - a.start).total_seconds() * a.price for a in allocs) / wh if wh else 0.0


def _plan(now: datetime, deadline: datetime, needs: list[Need], slots: list[Slot], ceiling_w: int | None,
          efficiency: float, share: bool, key: Callable[[Slot], tuple[Any, ...]] | None = None,
          spread: bool = False) -> tuple[list[Alloc], dict[str, float]]:
    eff = {n.device_id: n.efficiency or efficiency for n in needs}
    remaining = {n.device_id: max(0.0, (n.target_soc - n.soc) / 100 * n.capacity_wh) / eff[n.device_id] for n in needs}
    maxw = {n.device_id: n.max_charge_w for n in needs}
    fixed = {n.device_id for n in needs if n.fixed_rate}
    usable = [c for s in slots if (c := s.clipped(now, deadline))]
    allocs: list[Alloc] = []
    order = sorted(usable, key=key or (lambda s: (s.price, s.start)))
    if spread and not share:
        return _spread(order, remaining, maxw, fixed, eff, ceiling_w)
    for slot in order:
        hours = (slot.end - slot.start).total_seconds() / 3600        # > 0: clipped() drops an empty slot
        budget = ceiling_w if ceiling_w is not None else sum(maxw.values())
        if share:
            # fixed-rate batteries first (whole slots, most efficient first), then the rest share what is left in proportion to need
            for did in sorted((k for k in remaining if k in fixed), key=lambda k: (-eff[k], -remaining[k])):
                if remaining[did] < MIN_REMAINING_WH or budget <= 0 or maxw[did] > budget or maxw[did] < MIN_POWER_W:
                    continue
                allocs.append(Alloc(did, slot.start, slot.end, int(maxw[did]), slot.price))
                remaining[did] -= maxw[did] * hours
                budget -= int(maxw[did])
            want = {d: min(maxw[d], remaining[d] / hours) for d in remaining if d not in fixed and remaining[d] >= MIN_REMAINING_WH}
            if want and budget > 0:
                grant = {d: int(p) for d, p in want.items()} if sum(want.values()) <= budget else \
                    split_power(budget, [(d, remaining[d], want[d]) for d in want])
                for did in sorted(grant, key=lambda k: (-eff[k], -remaining[k])):
                    if grant[did] >= MIN_POWER_W:
                        allocs.append(Alloc(did, slot.start, slot.end, int(grant[did]), slot.price))
                        remaining[did] -= grant[did] * hours
            continue
        # when the house limit cannot feed everyone at once, the most efficient battery gets the cheapest slots
        for did in sorted(remaining, key=lambda k: (-eff[k], -remaining[k])):
            if remaining[did] < MIN_REMAINING_WH or budget <= 0:
                continue
            if did in fixed:
                # A battery that cannot be told a power charges at its own full rate for as long as it is on: give it whole
                # slots at that rate (it stops at its target), and only when the house limit has room for all of it.
                if maxw[did] > budget or maxw[did] < MIN_POWER_W:
                    continue
                p = int(maxw[did])
            else:
                p = int(min(maxw[did], remaining[did] / hours, budget))
            if p < MIN_POWER_W:
                continue
            allocs.append(Alloc(did, slot.start, slot.end, p, slot.price))
            remaining[did] -= p * hours
            budget -= p
    return sorted(allocs, key=lambda a: (a.start, a.device_id)), {k: v for k, v in remaining.items() if v > MIN_REMAINING_WH}


def _spread(order: list[Slot], remaining: dict[str, float], maxw: dict[str, int], fixed: set[str], eff: dict[str, float],
            ceiling_w: int | None) -> tuple[list[Alloc], dict[str, float]]:
    """_plan with spread charging (#286): the slots in tiers of one price, cheapest tier first. In each tier a battery whose
    power can be set takes what it still needs over the whole tier at one even power; a fixed-rate battery takes whole slots
    as before. What the house limit kept back is then topped up in the same tier, flat out, before a dearer tier is used."""
    tiers: list[list[Slot]] = []
    for sl in order:
        if tiers and abs(tiers[-1][0].price - sl.price) < 1e-9:
            tiers[-1].append(sl)
        else:
            tiers.append([sl])
    allocs: list[Alloc] = []
    rank = sorted(remaining, key=lambda k: (-eff[k], -remaining[k]))
    for tier in tiers:
        hours_all = sum((sl.end - sl.start).total_seconds() for sl in tier) / 3600
        even = {d: remaining[d] * SPREAD_MARGIN / hours_all for d in remaining if d not in fixed}
        used = {sl.start: 0 for sl in tier}
        for even_pass in (True, False):
            for sl in sorted(tier, key=lambda x: x.start):
                hours = (sl.end - sl.start).total_seconds() / 3600
                budget = (ceiling_w if ceiling_w is not None else sum(maxw.values())) - used[sl.start]
                for did in rank:
                    if remaining[did] < MIN_REMAINING_WH or budget <= 0:
                        continue
                    if did in fixed:
                        if not even_pass or maxw[did] > budget or maxw[did] < MIN_POWER_W:
                            continue
                        p = int(maxw[did])
                    else:
                        have = sum(a.power_w for a in allocs if a.device_id == did and a.start == sl.start)
                        cap = min(maxw[did], even[did]) if even_pass else maxw[did]
                        p = int(min(cap - have, remaining[did] / hours, budget))
                    if p < MIN_POWER_W:
                        continue
                    allocs.append(Alloc(did, sl.start, sl.end, p, sl.price))
                    remaining[did] -= p * hours
                    budget -= p
                    used[sl.start] += p
    merged: dict[tuple[str, datetime], Alloc] = {}
    for a in allocs:            # a top-up in a slot already given an even share: one allocation at the sum
        k = (a.device_id, a.start)
        merged[k] = a if k not in merged else Alloc(a.device_id, a.start, a.end, merged[k].power_w + a.power_w, a.price)
    return sorted(merged.values(), key=lambda a: (a.start, a.device_id)), {k: v for k, v in remaining.items() if v > MIN_REMAINING_WH}


def power_now(allocs: list[Alloc], device_id: str, now: datetime) -> int:
    return sum(a.power_w for a in allocs if a.device_id == device_id and a.start <= now < a.end)
