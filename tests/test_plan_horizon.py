"""The day plan looks further ahead when tomorrow's prices are known (#125)."""
from datetime import datetime, timedelta, timezone

from core.dayplan import BASE_HORIZON_H, MAX_HORIZON_H, plan_day, plan_horizon_h
from core.rates import Slot

UTC = timezone.utc
T = datetime(2026, 11, 10, 16, 0, tzinfo=UTC)
H = timedelta(hours=1)


def test_horizon_is_24_hours_with_a_charge_schedule_and_up_to_the_first_goal_otherwise():
    assert plan_horizon_h(T, [], grid_schedules=True) == BASE_HORIZON_H
    assert plan_horizon_h(T, [], grid_schedules=False) == MAX_HORIZON_H
    assert plan_horizon_h(T, [T + 15 * H], False) == BASE_HORIZON_H           # a goal before 24 h: never less than 24
    assert plan_horizon_h(T, [T + 30 * H, T + 40 * H], False) == 30.0        # the first goal's deadline
    assert plan_horizon_h(T, [T - H], False) == MAX_HORIZON_H                 # past ones do not count


def test_a_cheaper_price_tomorrow_is_planned_against_only_when_looked_for():
    # 16:00 today: 0.30 throughout, 0.20 tonight at 00:00 (8 h on), 0.02 the day after at 10:00 (42 h on)
    slots = [Slot(T + i * H, T + (i + 1) * H, 0.30) for i in range(48)]
    slots[8] = Slot(T + 8 * H, T + 9 * H, 0.20)
    slots[42] = Slot(T + 42 * H, T + 43 * H, 0.02)
    short = plan_day(T, slots, None, None, budget_wh=5000, export_max_w=0)
    long = plan_day(T, slots, None, None, budget_wh=5000, export_max_w=0, horizon_h=48)
    assert short is not None and long is not None
    assert short.until == T + 8 * H and short.horizon_h == 24.0
    assert long.until == T + 42 * H and long.horizon_h == 48 and long.as_dict()["horizon_h"] == 48
    assert long.threshold < short.threshold



def test_the_plan_looks_ahead_in_real_hours_on_the_night_the_clocks_change():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from core.dayplan import plan_horizon_h

    L = ZoneInfo("Europe/London")
    now = datetime(2027, 3, 27, 7, 0, tzinfo=L)                    # 07:00 the day before; a goal at 07:00 the day after the change
    assert plan_horizon_h(now, [datetime(2027, 3, 29, 7, 0, tzinfo=L)], False) == 47.0, "48 h on the wall clock, 47 real"
