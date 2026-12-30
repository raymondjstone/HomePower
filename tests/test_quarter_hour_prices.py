"""The length of a price slot makes no difference: the same prices in hours, half-hours or quarters give the same decisions (#1160)."""
from datetime import datetime, time, timedelta, timezone

import pytest
from core.dayplan import DayPlan, PlanSlot
from core.engine import DevIn, Settings, World, _buy_back, compute
from core.goals import Goal
from core.models import Actual, Capabilities, DeviceConfig, Mode
from core.rates import RateTable, Slot

NOW = datetime(2026, 6, 1, 18, 0, tzinfo=timezone.utc)


def world(step: int, soc: float, commanded: Mode | None = None) -> World:
    """Dear now (30p, and exporting pays as much), one cheap hour at 02:00, and a goal for 07:00."""
    slots = [Slot(NOW + timedelta(hours=h, minutes=m), NOW + timedelta(hours=h, minutes=m + step), 5.0 if h == 8 else 30.0)
             for h in range(24) for m in range(0, 60, step)]
    bat = DevIn(DeviceConfig("b", "b", "x", Capabilities(15000, 2500, 2500, 10)), Actual(True, soc=soc, power_w=0.0, mode=Mode.AUTO), commanded=commanded)
    return World(NOW, [bat], Settings(export_discharge=True), goals=[Goal("g", frozenset(), 80, time(7), source="grid")], grid_w=300.0,
                 rates=RateTable(slots), price_scale=0.01, price_now=0.3, export_price_now=0.3, buyback_price=0.05,
                 day_plan=DayPlan([PlanSlot(NOW, NOW + timedelta(hours=4), 0.3, 0.3, 1200.0, export_wh=8000.0)], export_now_w=2500))


@pytest.mark.parametrize("step", [60, 30, 15, 5])
def test_what_is_sold_can_be_bought_back_over_several_slots(step):
    res = compute(world(step, 80.0))
    assert res.wants["b"].mode is Mode.DISCHARGE and res.reasons["b"].startswith("paid export"), step


def test_the_price_up_to_which_it_can_be_bought_back():
    free = [(300.0, 7.0), (300.0, 5.0), (300.0, 9.0)]
    assert _buy_back(free, 300) == 5.0
    assert _buy_back(free, 500) == 7.0
    assert _buy_back(free, 900) == 9.0
    assert _buy_back(free, 901) is None
    assert _buy_back([], 1) is None
