"""'What if I had set the battery differently?' (HA-free): replays recorded house load and solar, half-hour by half-hour,
through a simple battery model, and prices the grid import and export on a tariff (see core/tariffs.py).

The model: solar feeds the house first, any surplus charges the battery (then is exported), any shortfall is met from the
battery down to the reserve (then imported). In cheap-rate periods the battery is also topped up from the grid to
`cheap_pct`, and the house runs from the grid then (the battery holds, as HomePower's does: emptying it into the house only to
buy the same energy back the same half-hour would lose a tenth of it). It is an estimate: a fixed 95% one-way efficiency, one battery made of all of yours, and none of HomePower's
other rules (limits, forecast, goals).

A scenario can also add battery capacity (`extra_kwh`, with power in proportion: another battery like the ones there) and
scale the solar (`solar_pct`: 150 = half as much solar again), to see what an expansion would have saved (#363)."""
from __future__ import annotations
from typing import Any

from .tariffs import _in_window, _rate

ONE_WAY = 0.95


def simulate(days: dict[str, dict[str, list[float]]], tariff: dict[str, Any], capacity_kwh: float, max_kw: float,
             reserve_pct: float = 10, cheap_pct: float = 0, extra_kwh: float = 0, solar_pct: float = 100) -> dict[str, Any]:
    grow = (capacity_kwh + max(0.0, extra_kwh)) / capacity_kwh if capacity_kwh > 0 else 1.0
    cap, step = float(capacity_kwh) * grow, float(max_kw) * grow * 0.5          # kWh the battery can move in a half-hour
    sun = max(0.0, solar_pct) / 100
    floor = cap * max(0.0, min(100.0, reserve_pct)) / 100
    target = cap * max(0.0, min(100.0, cheap_pct)) / 100
    soc = floor
    buy = earn = imp_total = exp_total = 0.0
    for k in sorted(days):
        d = days[k]
        for i in range(48):
            load, pv = d["load"][i], d["pv"][i] * sun
            rate = _rate(tariff, i)                                  # (the peak rate in its hours, #421)
            dear = tariff.get("dear") is not None and _in_window(i, tariff.get("dear_windows") or [])
            cheap = not dear and tariff["cheap"] is not None and _in_window(i, tariff["windows"])
            net = load - pv
            imp = exp = moved = 0.0                                  # `moved`: what the battery has already charged or discharged this half-hour
            if net < 0:                                              # surplus solar: battery first, then the grid
                put = min(-net, step, (cap - soc) / ONE_WAY)
                soc += put * ONE_WAY
                exp, moved = -net - put, put
            else:                                                    # shortfall: battery down to the reserve, then the grid
                take = 0.0 if cheap and target > floor else min(net, step, max(0.0, soc - floor) * ONE_WAY)
                soc -= take / ONE_WAY
                imp, moved = net - take, take
            if cheap and soc < target:                               # cheap-rate top-up from the grid
                add = min(step - moved, (target - soc) / ONE_WAY, (cap - soc) / ONE_WAY)
                soc += add * ONE_WAY
                imp += add
            buy += imp * rate
            earn += exp * tariff["export"]
            imp_total += imp
            exp_total += exp
    standing = tariff["standing"] * len(days)
    return {"cost": round(buy - earn + standing, 2), "import_kwh": round(imp_total, 1), "export_kwh": round(exp_total, 1)}
