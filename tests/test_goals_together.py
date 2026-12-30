"""Several goals under one house limit: one that is due later does not take what an earlier one is using (#1173)."""
from datetime import datetime, time, timedelta, timezone

from core.engine import DevIn, Settings, World, compute
from core.goals import Goal
from core.models import Actual, Capabilities, DeviceConfig, Mode
from core.rates import RateTable

NIGHT = datetime(2026, 12, 1, 0, 30, tzinfo=timezone.utc)
CAP = 3000


def night(levels):
    """Three batteries due at 02:00 on a 3 kW limit, one of which picks its own rate, and a fourth (`extra`) with only the later
    goal, which is for all of them: (levels at 02:00, the most they took together)."""
    caps = {"a": Capabilities(16000, 2500, 2500, 10), "extra": Capabilities(5000, 2500, 2500, 10),
            "own": Capabilities(10000, 2500, 2500, 10, power_control=False), "b": Capabilities(16000, 5000, 5000, 10)}
    soc, mode, power = dict(levels), dict.fromkeys(caps), dict.fromkeys(caps, 0)
    goals = [Goal("late", frozenset(), 80, time(7), max_power_w=1500), Goal("early", frozenset({"a", "own", "b"}), 80, time(2))]
    rates, most = RateTable([], peak=30.0, offpeak=8.0, offpeak_start=time(0, 30), offpeak_end=time(5)), 0
    for minute in range(0, 90, 2):
        now = NIGHT + timedelta(minutes=minute)
        devs = [DevIn(DeviceConfig(k, k, "x", c), Actual(True, soc=float(int(soc[k])), power_w=float(power[k]), mode=mode[k] or Mode.AUTO, set_power_w=power[k]),
                      commanded=mode[k], release_pending=mode[k] is not None) for k, c in caps.items()]
        wants = compute(World(now, devs, Settings(charge_cap_w=CAP), goals=goals, rates=rates, price_now=0.08, grid_w=300.0 + sum(power.values()))).wants
        for k in caps:
            on = k in wants and wants[k].mode is Mode.CHARGE
            mode[k], power[k] = (Mode.CHARGE, wants[k].power_w or caps[k].max_charge_w) if on else (Mode.HOLD if k in wants else None, 0)
            soc[k] = min(80.0, soc[k] + power[k] / 30 * 0.92 / caps[k].capacity_wh * 100)
        most = max(most, sum(power.values()))
    return soc, most


def test_the_goal_due_first_keeps_what_it_takes_of_the_limit():
    soc, most = night({"a": 74.0, "extra": 52.0, "own": 57.0, "b": 74.0})
    assert min(soc[k] for k in ("a", "own", "b")) > 77 and most <= CAP, soc
