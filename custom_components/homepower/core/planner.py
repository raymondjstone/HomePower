"""Goal planner: reach a target charge by a deadline using the cheapest price slots."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from math import isfinite

from .grid import split_power
from .rates import Slot, cheapest_first

MIN_POWER_W = 50
MIN_REMAINING_WH = 25     # a need smaller than this is met: it is not worth a command, and in a short clipped slot it would become a huge power
LEAST_SHARE = 0.01        # ... or smaller than this share of a small battery: 25 Wh is 5 % of a 500 Wh one, which stopped that far short (#1017)
CHEAPER = 0.01            # another way of sharing the house limit is taken only when it costs at least this share less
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
    priority: int = 0          # the lower number is served first under a shared limit
    charging: bool = False     # charging already: under a shared limit it carries on, before another that needs as much (#1156)
    set_w: int = 0             # the power it charges at now: of two that are charging, the one with more of the limit keeps it (#1161)


CARRY_ON_WH, CARRY_ON_COST = 50, 0.02     # another way of sharing the limit that stops nothing may leave this much more short, or cost this share more
SPREAD_KEEP = 1.005           # charging spread out goes on while it costs no more than this times charging flat out (started only at the same cost)
SWITCH_MIN, SWITCH_FOR_MIN = 15, 2     # batteries that do not all fit under the limit change places only in the first 2 minutes of a quarter of an hour
CARRY_ON_H = 0.25              # (tight) a battery that is charging goes before one that needs up to this much longer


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
                key: Callable[[Slot], tuple[Any, ...]] | None = None, spread: bool = False,
                left: dict[datetime, int] | None = None) -> tuple[list[Alloc], dict[str, float]]:
    """Fill the cheapest slots first (or in the order `key` gives: core/carbon.rank blends in the grid's carbon). Returns
    (allocations, unmet energy in Wh per device).

    When the batteries share a house limit, the most efficient one takes the cheapest slots. If that leaves a battery short of its
    target that a fair split would have reached, the energy is shared out in proportion to what each still needs instead.

    `left`: what other goals leave of the house limit in the half-hours they use (by its start), where that is less than `ceiling_w`.

    `spread` (Settings, #286): among half-hours at the same price a battery whose power can be set charges at the lowest
    power that still gets there (with SPREAD_MARGIN), over all of them, rather than flat out in the first few: the same cost,
    less heat and conversion loss, and less time sitting full. Each cycle plans again from what is left, so it keeps up."""
    if spread:
        # spread may never cost more or reach less than charging flat out (#301): under a house limit, batteries spread thin
        # over every cheap slot can leave no room there for a fixed-rate battery's whole power, which then charges dearer
        flat = plan_charge(now, deadline, needs, slots, ceiling_w, efficiency, key, left=left)
        # as good as each other but for a hair, whole per cents of charge had the two take turns every few minutes, all night
        # (#1162): the way that stops nothing goes on, for as long as the other is not clearly better
        on = [n.device_id for n in needs if n.charging]
        # (then as it was planned when nothing charged yet: last in the cheap hours to come, what charges now was left a little less there,
        # the whole way cost too much for it, and it was started and stopped at every cycle, #1405)
        for asked in (needs, [replace(n, charging=False) for n in needs])[:2 if on else 1]:
            even = _plan(now, deadline, asked, slots, ceiling_w, efficiency, share=False, key=key, spread=True, left=left)
            cut, cut_flat = (sum(not power_now(way[0], k, now) for k in on) for way in (even, flat))
            dearer = 1.001 if cut or not on else SPREAD_KEEP
            if (sum(even[1].values()) <= sum(flat[1].values()) + MIN_REMAINING_WH and cut <= cut_flat
                    and _unit_price(even[0]) <= _unit_price(flat[0]) * dearer + 1e-9):
                return even
        return flat
    plan = _plan(now, deadline, needs, slots, ceiling_w, efficiency, share=False, key=key, left=left)
    if ceiling_w is not None and len(needs) > 1:
        rank = {n.device_id: n.priority for n in needs}
        now_on = {n.device_id for n in needs if n.charging}
        need_wh = {n.device_id: _need_wh(n, efficiency) for n in needs}
        ways = [plan]
        # a shared house limit: also shared by need, and with the battery that has the least time to spare first. One that gets
        # further is better; else one that costs clearly less (a slow battery pushed out of the cheap hours pays the dear rate, #724)
        for other in (_plan(now, deadline, needs, slots, ceiling_w, efficiency, share=True, key=key, left=left),
                      _plan(now, deadline, needs, slots, ceiling_w, efficiency, share=False, key=key, tight=True, left=left)):
            if any(short > plan[1].get(k, 0.0) + MIN_REMAINING_WH and any(r > rank[k] for r in rank.values()) for k, short in other[1].items()):
                continue            # it would leave a battery shorter that the user put before another
            ways.append(other)
            gain = sum(plan[1].values()) - sum(other[1].values())
            if gain > MIN_REMAINING_WH or (gain >= -MIN_REMAINING_WH and (now_costs := _cost(plan[0], key, need_wh)) - _cost(other[0], key, need_wh) > CHEAPER * abs(now_costs)):
                plan = other
        # as good as the one chosen, and it stops nothing that is charging: that one, or a step in a level read in whole per cent
        # had them take turns (#1156)
        def stopped(way: tuple[list[Alloc], dict[str, float]]) -> set[str]:
            return {k for k in now_on if not power_now(way[0], k, now)}
        # (a level read in whole per cent may be this far out: one point of the largest, #1163)
        margin = max(CARRY_ON_WH, *(n.capacity_wh / 100 / (n.efficiency or efficiency) for n in needs))
        short, costs = sum(plan[1].values()) + margin, _cost(plan[0], key, need_wh)
        plan = next((x for x in ways if stopped(x) < stopped(plan) and sum(x[1].values()) <= short and _cost(x[0], key, need_wh) - costs <= CARRY_ON_COST * abs(costs)), plan)
        # Else it goes on to the end of its quarter of an hour: every step of a level read in whole per cent moved what each needs, and
        # with it who charges now, and batteries that do not all fit took turns every minute (#1349)
        if stopped(plan) and now.minute % SWITCH_MIN >= SWITCH_FOR_MIN:
            kept = _plan(now, deadline, needs, slots, ceiling_w, efficiency, share=False, key=key, left=left, keep=True)
            stay = [x for x in (*ways, kept) if stopped(x) < stopped(plan)]
            plan = min(stay, key=lambda x: (len(stopped(x)), sum(x[1].values()), _cost(x[0], key, need_wh)), default=plan)
        if plan[1]:
            return _flat_out(now, plan[0], needs, ceiling_w, left or {}), plan[1]
    return plan


def _flat_out(now: datetime, allocs: list[Alloc], needs: list[Need], ceiling_w: int, left: dict[datetime, int]) -> list[Alloc]:
    """What is planned for this half-hour is done sooner, where the limit has room for it: the time left over is for a battery that
    would end short. Charging at half power through the half-hour, the rest of the limit went unused (#1171). (Booked for all of the
    half-hour, as one that picks its own rate is.)"""
    present = [a for a in allocs if a.start <= now < a.end]
    room = min([ceiling_w, *(left[a.start] for a in present if a.start in left)]) - sum(a.power_w for a in present)
    out = [a for a in allocs if a not in present]
    most = {n.device_id: n.max_charge_w for n in needs if not n.fixed_rate}
    for a in present:
        more = max(0, min(room, most.get(a.device_id, 0) - a.power_w))
        room -= more
        out.append(replace(a, power_w=a.power_w + more))
    return sorted(out, key=lambda a: (a.start, a.device_id))


def _need_wh(n: Need, efficiency: float) -> float:
    return max(0.0, (n.target_soc - n.soc) / 100 * n.capacity_wh) / (n.efficiency or efficiency)


def _cost(allocs: list[Alloc], key: Callable[[Slot], tuple[Any, ...]] | None, need_wh: dict[str, float] | None = None) -> float:
    """What a plan costs, in price x kWh; with another order asked for (carbon), by that order's own figure. `need_wh`: what each
    battery still takes. One that picks its own rate is booked for whole half-hours and stops at its target: counted in full, that
    changed which way of sharing was the cheapest at every per cent, and two batteries took turns all day (#1170)."""
    left, total = dict(need_wh or {}), 0.0
    for a in sorted(allocs, key=lambda a: a.start):
        wh = a.power_w * (a.end - a.start).total_seconds() / 3600
        if need_wh is not None:
            wh = min(wh, left[a.device_id])
            left[a.device_id] -= wh
        total += wh / 1000 * (a.price if key is None else float(key(Slot(a.start, a.end, a.price))[0]))
    return total


def _unit_price(allocs: list[Alloc]) -> float:
    """What the energy of a plan costs on average (0 with none)."""
    wh = sum(a.power_w * (a.end - a.start).total_seconds() for a in allocs)
    return sum(a.power_w * (a.end - a.start).total_seconds() * a.price for a in allocs) / wh if wh else 0.0


def _plan(now: datetime, deadline: datetime, needs: list[Need], slots: list[Slot], ceiling_w: int | None,
          efficiency: float, share: bool, key: Callable[[Slot], tuple[Any, ...]] | None = None,
          spread: bool = False, tight: bool = False, left: dict[datetime, int] | None = None,
          keep: bool = False) -> tuple[list[Alloc], dict[str, float]]:
    eff = {n.device_id: n.efficiency or efficiency for n in needs}
    remaining = {n.device_id: _need_wh(n, efficiency) for n in needs}
    maxw = {n.device_id: n.max_charge_w for n in needs}
    least = {n.device_id: min(MIN_REMAINING_WH, LEAST_SHARE * n.capacity_wh) for n in needs}
    first = {n.device_id: n.priority for n in needs}
    fixed = {n.device_id for n in needs if n.fixed_rate}
    now_on = {n.device_id: n.set_w for n in needs if n.charging}
    usable = [c for s in slots if (c := s.clipped(now, deadline))]
    allocs: list[Alloc] = []
    order = sorted(usable, key=key or cheapest_first(usable))
    if spread and not share:
        return _spread(order, remaining, maxw, fixed, eff, ceiling_w, least, first, left or {}, now_on)
    # What is charging carries on: it goes first in this half-hour, and last in those taken before it (cheaper ones, later). First there
    # too, it had what it needs in the cheap hours, and this one went to the other: the two took turns at every cycle (#1172)
    at = next((i for i, s in enumerate(order) if s.start <= now < s.end), len(order))
    for i, slot in enumerate(order):
        on = -1 if i < at else 1
        hours = (slot.end - slot.start).total_seconds() / 3600        # > 0: clipped() drops an empty slot
        budget = min(ceiling_w if ceiling_w is not None else sum(maxw.values()), (left or {}).get(slot.start, sum(maxw.values())))
        if share:
            # fixed-rate batteries first (whole slots, most efficient first), then the rest share what is left in proportion to need
            for did in sorted((k for k in remaining if k in fixed), key=lambda k: (-eff[k], on * (k not in now_on), -remaining[k])):
                if remaining[did] < least[did] or budget <= 0 or maxw[did] > budget or maxw[did] < MIN_POWER_W:
                    continue
                allocs.append(Alloc(did, slot.start, slot.end, int(maxw[did]), slot.price))
                remaining[did] -= maxw[did] * hours
                budget -= int(maxw[did])
            want = {d: min(maxw[d], remaining[d] / hours) for d in remaining if d not in fixed and remaining[d] >= least[d]}
            if want and budget > 0:
                grant = {d: int(p) for d, p in want.items()} if sum(want.values()) <= budget else \
                    split_power(budget, [(d, remaining[d], want[d]) for d in want])
                for did in sorted(grant, key=lambda k: (-eff[k], -remaining[k])):
                    if grant[did] >= MIN_POWER_W:
                        allocs.append(Alloc(did, slot.start, slot.end, int(grant[did]), slot.price))
                        remaining[did] -= grant[did] * hours
            continue
        # when the house limit cannot feed everyone at once, the most efficient battery gets the cheapest slots (tight: the one
        # that needs the longest at its own power). Of equal ones the one that is charging carries on: by need alone they swapped
        # places every few minutes, all night (#1156)
        # (`keep`: what charges keeps what it has in this half-hour, before any other)
        held = now_on if keep and i == at else {}
        for did in sorted(remaining, key=lambda k: (k not in held, first[k], -remaining[k] / max(maxw[k], 1) - (on * CARRY_ON_H * (0.5 + 0.5 * min(1.0, now_on[k] / max(maxw[k], 1))) if k in now_on else 0.0) if tight else 0.0,
                                                    -eff[k], on * (k not in now_on), -on * now_on.get(k, 0), -remaining[k])):
            if remaining[did] < least[did] or budget <= 0:
                continue
            if did in fixed:
                # A battery that cannot be told a power charges at its own full rate for as long as it is on: give it whole
                # slots at that rate (it stops at its target), and only when the house limit has room for all of it.
                if maxw[did] > budget or maxw[did] < MIN_POWER_W:
                    continue
                p = int(maxw[did])
            else:
                p = int(min(maxw[did], max(remaining[did] / hours, MIN_POWER_W if least[did] < MIN_REMAINING_WH else 0), budget))
                p = min(p, held.get(did) or p)
            if p < MIN_POWER_W:
                continue
            allocs.append(Alloc(did, slot.start, slot.end, p, slot.price))
            remaining[did] -= p * hours
            budget -= p
    return sorted(allocs, key=lambda a: (a.start, a.device_id)), {k: v for k, v in remaining.items() if v > MIN_REMAINING_WH}


def _spread(order: list[Slot], remaining: dict[str, float], maxw: dict[str, int], fixed: set[str], eff: dict[str, float],
            ceiling_w: int | None, least: dict[str, float], first: dict[str, int], left: dict[datetime, int],
            now_on: dict[str, int]) -> tuple[list[Alloc], dict[str, float]]:
    """_plan with spread charging (#286): the slots in tiers of one price, cheapest tier first. In each tier a battery whose
    power can be set takes what it still needs over the whole tier at one even power; a fixed-rate battery takes whole slots
    as before. What the house limit kept back is then topped up in the same tier, flat out, before a dearer tier is used."""
    tiers: list[list[Slot]] = []
    low = order[0].start if order else datetime.min
    for sl in order:
        # (a tier is filled evenly: not one from both before the cheap hours and after them, see cheapest_first)
        if tiers and abs(tiers[-1][0].price - sl.price) < 1e-9 and (tiers[-1][0].start < low) == (sl.start < low):
            tiers[-1].append(sl)
        else:
            tiers.append([sl])
    allocs: list[Alloc] = []
    now = min((sl.start for sl in order), default=low)
    at = next((i for i, tier in enumerate(tiers) if any(sl.start == now for sl in tier)), len(tiers))
    for i, tier in enumerate(tiers):
        on = -1 if i < at else 1              # (last in the cheaper half-hours that come later, as in _plan)
        # (one that picks its own rate first: the others go around its whole half-hours, which cost the same here. After them it found room
        # only where they happened to leave all of it, and the way was dropped and taken again every few minutes, #1405)
        rank = sorted(remaining, key=lambda k: (first[k], k not in fixed, -eff[k], on * (k not in now_on), -on * now_on.get(k, 0), -remaining[k]))
        hours_all = sum((sl.end - sl.start).total_seconds() for sl in tier) / 3600
        even = {d: remaining[d] * SPREAD_MARGIN / hours_all for d in remaining if d not in fixed}
        used = {sl.start: 0 for sl in tier}
        for even_pass in (True, False):
            for sl in sorted(tier, key=lambda x: x.start):
                hours = (sl.end - sl.start).total_seconds() / 3600
                budget = min(ceiling_w if ceiling_w is not None else sum(maxw.values()), left.get(sl.start, sum(maxw.values()))) - used[sl.start]
                for did in rank:
                    if remaining[did] < least[did] or budget <= 0:
                        continue
                    if did in fixed:
                        if not even_pass or maxw[did] > budget or maxw[did] < MIN_POWER_W:
                            continue
                        p = int(maxw[did])
                    else:
                        have = sum(a.power_w for a in allocs if a.device_id == did and a.start == sl.start)
                        cap = min(maxw[did], even[did]) if even_pass else maxw[did]
                        p = int(min(cap - have, max(remaining[did] / hours, MIN_POWER_W if least[did] < MIN_REMAINING_WH else 0), budget))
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
