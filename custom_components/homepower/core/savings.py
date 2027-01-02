"""'Which settings would save me money?' (#1441, HA-free): the recorded house load and solar replayed once as things are set now, and once
with each money setting changed, on the tariff the user is on. The battery is the what-if's (core/whatif.py: one made of all of them,
with their measured efficiency), which is told here to:

- charge to a level in the cheap hours (a goal);
- hold in the cheap hours, so that what it stored is there for the dear ones ("save the battery for peak hours");
- hold at the standard rate what the peak rate's hours are likely to need ("keep stored energy for dearer hours");
- send out, where that pays, what the house is not likely to need before the next cheap hours (paid export).

"Likely" is the average of the days replayed, half-hour by half-hour: HomePower does not know the day ahead either. The days are gone
through twice and the second time counts: the battery begins as full as it ends, or what is left in it would make a fuller one look dear
(#1460). It is an estimate, to put the settings in order."""
from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import product
from typing import Any

from .tariffs import day_rates

MIN_DAYS = 14
MONTH = 365.25 / 12
LEVELS = (0, 50, 80, 100)
DEARER = 1.1                 # a rate this much above another is worth waiting for
NEAR = 0.1                   # kWh bought that are this near (a share of those without cheap charging) are as good as the same
LEAST = 0.2                  # a saving below this a month is no reason to change anything


@dataclass(frozen=True, slots=True)
class Plan:
    cheap_pct: int = 0
    save_for_peak: bool = False
    hold_for_dearer: bool = False
    export_discharge: bool = False


@dataclass(frozen=True, slots=True)
class Cells:
    kwh: float
    kw: float
    reserve_pct: float
    one_way: float
    wear: float = 0.0        # per kWh taken out
    export_kw: float | None = None       # the most that may go out


def _usual(days: dict[str, dict[str, list[float]]]) -> list[float]:
    """What the house usually needs beyond its solar in each half-hour."""
    return [sum(max(0.0, _load(d, i) - d["pv"][i]) for d in days.values()) / len(days) for i in range(48)]


def _load(d: dict[str, list[float]], i: int) -> float:
    return d["load"][i] + (d["port"][i] if "port" in d else 0.0)


def _ahead(rates: list[tuple[float, bool]], i: int) -> list[int]:
    """The half-hours after this one until the next cheap one (a day's, where none is cheap)."""
    out = []
    for n in range(1, 48):
        j = (i + n) % 48
        if rates[j][1]:
            break
        out.append(j)
    return out


def replay(days: dict[str, dict[str, list[float]]], tariff: dict[str, Any], c: Cells, p: Plan) -> float:
    """What these days would have cost with the battery told this (without the standing charge)."""
    return _run(days, tariff, c, p)[0]


def charged_by_itself(days: dict[str, dict[str, list[float]]], tariff: dict[str, Any], c: Cells, now: Plan) -> Plan:
    """The plan as it really is, where nothing known to HomePower charges in the cheap hours (#1460): a battery may do so by a schedule of
    its own. Told by what was really bought outside them: the fullest level that explains it, or none where doing without explains it too."""
    rates = day_rates(tariff)
    if now.cheap_pct or not any(x for _, x in rates):
        return now
    real = sum(x for d in days.values() for x, (_, cheap) in zip(d["imp"], rates, strict=True) if not cheap)
    dear = {v: _run(days, tariff, c, replace(now, cheap_pct=v))[1] for v in LEVELS}
    off = {v: abs(x - real) for v, x in dear.items()}
    near = [v for v in LEVELS if off[v] <= min(off.values()) + NEAR * dear[0]]
    return now if 0 in near else replace(now, cheap_pct=max(near))


def _run(days: dict[str, dict[str, list[float]]], tariff: dict[str, Any], c: Cells, p: Plan) -> tuple[float, float]:
    """(the cost, kWh bought outside the cheap hours)"""
    rates, usual = day_rates(tariff), _usual(days)
    step, floor, target = c.kw / 2, c.kwh * c.reserve_pct / 100, c.kwh * p.cheap_pct / 100
    lowest, export = min(r for r, _ in rates), float(tariff["export"])
    ahead = [_ahead(rates, i) for i in range(48)]
    later = [sum(usual[j] for j in ahead[i]) for i in range(48)]                                       # all of it until it is cheap again ...
    dearer = [sum(usual[j] for j in ahead[i] if rates[j][0] > rates[i][0] * DEARER) for i in range(48)]   # ... and in dearer hours than this
    sells = p.export_discharge and target > floor and any(x for _, x in rates) and export > lowest / c.one_way ** 2 + c.wear
    soc, cost, dear = floor, 0.0, 0.0
    for n, k in enumerate(sorted(days) * 2):
        if n == len(days):
            cost = dear = 0.0
        d = days[k]
        for i in range(48):
            rate, cheap = rates[i]
            net, moved, grid = _load(d, i) - d["pv"][i], 0.0, 0.0
            if net < 0:
                moved = min(-net, step, max(0.0, c.kwh - soc) / c.one_way)
                soc += moved * c.one_way
                grid = net + moved
            else:
                have = max(0.0, soc - floor) * c.one_way
                if cheap and (p.save_for_peak or target > floor):
                    have = 0.0
                elif p.hold_for_dearer:
                    have = max(0.0, have - dearer[i])
                moved = min(net, step, have)
                out = moved
                if sells and not cheap:
                    more = min(step - moved, max(0.0, (soc - floor) * c.one_way - moved - later[i]))
                    if c.export_kw is not None:
                        more = min(more, c.export_kw / 2)
                    out += more if moved >= net - 1e-9 else 0.0
                soc -= out / c.one_way
                cost += out * c.wear
                grid, moved = net - out, out
            if cheap and soc < target:
                add = min(step - moved, (target - soc) / c.one_way)
                soc += add * c.one_way
                grid += add
            cost += grid * (rate if grid > 0 else export)
            if not cheap:
                dear += max(0.0, grid)
    return cost, dear


def advise(days: dict[str, dict[str, list[float]]], tariff: dict[str, Any], c: Cells, now: Plan) -> dict[str, Any]:
    """{"now": cost a month as set, "rows": [{"key", "on", "pct", "month"}...], "best": {..., "month"}}: for each setting, what it would
    save a month when it is off, and what it saves already when it is on; the largest first. `best`: all of them at their best together."""
    month, rates = MONTH / len(days), day_rates(tariff)
    cost: dict[Plan, float] = {}

    def of(p: Plan) -> float:
        if p not in cost:
            cost[p] = replay(days, tariff, c, p) * month
        return cost[p]

    cheap = any(x for _, x in rates)
    other = {r for r, x in rates if not x}
    use = {"save_for_peak": cheap, "hold_for_dearer": bool(other) and max(other) > min(other) * DEARER, "export_discharge": cheap and tariff["export"] > 0}
    rows = []
    levels = sorted({*(LEVELS if cheap else ()), now.cheap_pct})
    least = min(of(replace(now, cheap_pct=v)) for v in levels) + LEAST
    top = now.cheap_pct if of(now) <= least else max(v for v in levels if of(replace(now, cheap_pct=v)) <= least)      # (of those as good, the fullest: more in a power cut)
    if cheap:
        rows.append({"key": "cheap_pct", "on": top == now.cheap_pct, "pct": top,
                     "month": round(of(replace(now, cheap_pct=0)) - of(now) if top == now.cheap_pct else of(now) - of(replace(now, cheap_pct=top)), 2)})
    for k, there in use.items():
        if there:
            on = bool(getattr(now, k))
            rows.append({"key": k, "on": on, "pct": None, "month": round((of(replace(now, **{k: not on})) - of(now)) * (1 if on else -1), 2)})
    plans = [Plan(v, *flags) for v, *flags in product(levels, *((False, True) if use[k] else (getattr(now, k),) for k in use))]

    def changed(p: Plan) -> int:
        return sum(getattr(p, k) != getattr(now, k) for k in ("cheap_pct", *use))
    low = min(of(p) for p in plans)
    best = min((p for p in plans if of(p) <= low + LEAST), key=lambda p: (changed(p), -p.cheap_pct, of(p)))      # (the fewest changes that do it)
    return {"now": round(of(now), 2), "rows": sorted(rows, key=lambda r: (r["on"], -r["month"])),
            "best": {"cheap_pct": best.cheap_pct, **{k: getattr(best, k) for k, there in use.items() if there}, "month": round(of(now) - of(best), 2), "same": changed(best) == 0}}
