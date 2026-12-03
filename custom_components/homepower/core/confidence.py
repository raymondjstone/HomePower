"""How sure is a goal's finish? A range instead of one figure (HA-free).

A goal's plan charges just enough to reach its target, assuming every planned half-hour charges at the planned power. How
closely each battery has really charged at the power it was told (plan against actual, charging half-hours only) says how
far off that may be: the low and high ends use the poorer and better tenth of those half-hours (10th and 90th
percentiles). With too little history there is no range: the panel says it is still learning. (A goal that counts on
tomorrow's solar has a lower target to start with; that solar comes after the deadline, so it does not move the finish.)"""
from __future__ import annotations

from typing import Any

MIN_SAMPLES = 4


def _pct(values: list[float], q: float) -> float:
    s = sorted(values)
    i = (len(s) - 1) * q
    lo = int(i)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (i - lo)


def charge_ratios(plan_days: dict[str, dict[str, dict[str, list[float]]]], device_ids: set[str]) -> list[float]:
    """Per half-hour, the power the battery really charged at over what it was told (charging half-hours only, 0..1.5)."""
    out = []
    for devs in plan_days.values():
        for did, r in devs.items():
            if did not in device_ids:
                continue
            for i in range(48):
                if r["pn"][i] and r["an"][i]:
                    planned, actual = r["ps"][i] / r["pn"][i], r["as"][i] / r["an"][i]
                    if planned >= 100:
                        out.append(max(0.0, min(1.5, actual / planned)))
    return out


def goal_range(soc_now: float, capacity_wh: float, planned_wh: float, target: int, ratios: list[float]) -> dict[str, Any] | None:
    """Where the goal's batteries are likely to finish (% of their capacity): low / mid / high, the target, how many
    half-hours the range is drawn from, and whether the middle falls short. `planned_wh` = the charging planned before the
    deadline. None with no capacity or too little history."""
    if capacity_wh <= 0 or len(ratios) < MIN_SAMPLES:
        return None

    def at(q: float) -> int:
        return round(max(0.0, min(100.0, soc_now + 100 * planned_wh * _pct(ratios, q) / capacity_wh)))
    mid = at(0.5)
    return {"low": at(0.1), "mid": mid, "high": at(0.9), "target": target, "slots": len(ratios), "short": mid < target}
