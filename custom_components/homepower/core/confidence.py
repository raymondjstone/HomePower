"""How sure is a goal's finish? A range instead of one figure (HA-free).

A goal's plan charges just enough to reach its target, assuming every planned half-hour charges at the planned power. How
closely each battery has really charged at the power it was told (plan against actual, charging half-hours only) says how
far off that may be: the low and high ends use the poorer and better tenth of those half-hours (10th and 90th
percentiles). The plan is worked out again all the time, so what is missing so far is charged in the time left before the
deadline: only where that is too short, at the power really taken, does a goal end below its plan (#1333). With too little history there is no range: the panel says it is still learning. (A goal that counts on
tomorrow's solar has a lower target to start with; that solar comes after the deadline, so it does not move the finish.)"""
from __future__ import annotations

from typing import Any

from .insights import told_slot

MIN_SAMPLES = 4
SHORT_PTS = 2         # a middle this near the target is the target: the plan is worked out again all the time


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
                told = told_slot(r, i)
                if told is not None and told[0] >= 100:
                    out.append(max(0.0, min(1.5, told[1] / told[0])))
    return out


def goal_range(soc_now: float, capacity_wh: float, parts: list[tuple[float, float]], target: int, ratios: list[float]) -> dict[str, Any] | None:
    """Where the goal's batteries are likely to finish (% of their capacity): low / mid / high, the target, how many
    half-hours the range is drawn from, and whether the middle falls short. `parts`: for each battery the charging planned before
    the deadline, and the most it could take by then, both less what is lost on the way in. None with no capacity or too little history."""
    if capacity_wh <= 0 or len(ratios) < MIN_SAMPLES:
        return None

    def at(q: float) -> int:
        ratio = _pct(ratios, q)
        gets = sum(min(planned, max(planned, most) * ratio) for planned, most in parts)
        return round(max(0.0, min(100.0, soc_now + 100 * gets / capacity_wh)))
    mid = at(0.5)
    return {"low": at(0.1), "mid": mid, "high": at(0.9), "target": target, "slots": len(ratios), "short": mid < target - SHORT_PTS}
