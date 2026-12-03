"""Edge cases of the HA-free core that the larger tests do not reach."""
import pytest

from core.grid import split_power
from core.insights import Health
from core.sanity import readings_disagree
from core.settings import SettingsError, clean
from core.tracking import OwnCounters


def test_split_power_stops_when_nothing_more_can_be_placed():
    # every battery already at its tiny maximum: nothing more is placed, and the loop ends rather than spinning
    assert split_power(5000, [("a", 1.0, 1e-9), ("b", 1.0, 1e-9)]) == {"a": 0, "b": 0}
    assert split_power(3000, [("a", 1.0, 1000), ("b", 3.0, 5000)]) == {"a": 750, "b": 2250}


def test_no_reading_never_disagrees():
    assert not readings_disagree(None, 1500) and not readings_disagree(1500, None)


def test_a_base_load_out_of_range_is_refused():
    with pytest.raises(SettingsError, match="base_load_w"):
        clean({"base_load_w": 60000})
    assert clean({"base_load_auto": True, "base_load_w": 400})["base_load_auto"] is True


def test_damaged_saved_counters_are_left_out():
    assert OwnCounters({"a": "junk", "b": {"2026-11-30": {"own0": [1, 1], "hp0": [1, 1], "own": [2, 2], "hp": [2, 2]}}}).days == \
        {"b": {"2026-11-30": {"own0": [1.0, 1.0], "hp0": [1.0, 1.0], "own": [2.0, 2.0], "hp": [2.0, 2.0]}}}


def test_a_week_that_ends_on_other_counters_than_it_began_is_not_judged():
    h = Health()
    h.update("2026-W44", {"x1": (500.0, 440.0, 5.0, True)})      # the battery's own counters
    h.update("2026-W45", {"x1": (12.0, 11.0, 5.0, False)})       # the week ends on HomePower's: not comparable
    assert h.efficiency("x1") == [] and h.base["x1"]["own"] == 0.0


def test_ledger_an_empty_battery_takes_the_price_of_the_next_charge_and_old_days_go():
    from core.energy import Ledger
    led = Ledger()
    led.add("2026-01-01", "a", 0.0, 1.0, 0.0, 0.0, 0.10, 0.05, 0.0)          # seen empty
    led.add("2026-01-01", "a", 0.01, 1.0, 0.0, 0.0, 0.30, 0.05, 0.0)         # a little in, still empty: that price sets the cost
    assert led.stored_cost("a") == 0.30
    for n in range(Ledger.KEEP_DAYS + 3):
        led.add(f"day{n:04d}", "a", 1.0, 1.0, 0.5, 0.0, 0.10, 0.05, 5.0)
    assert len(led.days) == Ledger.KEEP_DAYS and "day0000" not in led.days


def test_a_goal_on_no_weekday_has_no_deadline():
    import datetime as dt
    from core.goals import Goal, next_deadline
    g = Goal("g", frozenset(), 80, dt.time(7, 0), days=frozenset())
    assert next_deadline(g, dt.datetime(2026, 11, 30, 12, tzinfo=dt.timezone.utc)) is None


def test_cheap_hours_are_not_guessed_from_too_little_or_from_alternating_prices():
    import datetime as dt
    from core.rates import infer_offpeak
    tz, t0 = dt.timezone.utc, dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
    assert infer_offpeak([(t0, 0.2)], t0 + dt.timedelta(days=3), tz) is None                       # one price: nothing to read
    half = dt.timedelta(minutes=30)
    # half the day never seen (prices only from noon): no guess
    noon = [(t0 + dt.timedelta(hours=12) + i * half, 0.3 if i % 2 else 0.1) for i in range(4)]
    assert infer_offpeak(noon, t0 + dt.timedelta(hours=14), tz) is None
    assert infer_offpeak(noon, t0 + dt.timedelta(hours=14), tz, min_days=0.05) is None     # (even when a short history is allowed)
    # prices that change every half-hour (cheap, dear, cheap...): no single cheap block
    alt = [(t0 + i * half, 0.1 if i % 2 == 0 else 0.3) for i in range(48 * 3)]
    assert infer_offpeak(alt, t0 + dt.timedelta(days=3), tz) is None


def test_split_power_shares_never_add_up_to_more_than_the_total():
    # each share rounded on its own would give 334 + 334 + 334 = 1002 W against a 1000 W limit
    got = split_power(1000, [("a", 1.0, 5000), ("b", 1.0, 5000), ("c", 1.0, 5000)])
    assert sum(got.values()) == 1000 and sorted(got.values()) == [333, 333, 334]
    # the shares the goal planner found going a watt over a house limit
    got = split_power(1000, [("a", 728.4, 2000), ("b", 113.3, 2000), ("c", 160.3, 2000)])
    assert sum(got.values()) <= 1000
    # a share capped at its maximum is never given a spare watt beyond it
    got = split_power(1000.9, [("a", 1.0, 500), ("b", 1.0, 2000)])
    assert got["a"] == 500 and sum(got.values()) == 1000


def test_goal_shares_stay_within_the_house_limit():
    from datetime import datetime, timedelta, timezone

    from core.planner import Need, plan_charge
    from core.rates import Slot

    now = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)
    slots = [Slot(now + timedelta(minutes=30 * i), now + timedelta(minutes=30 * (i + 1)), 7.0) for i in range(2)]
    # three batteries a fair share reaches and the greedy plan does not: shared in proportion to need, under the 1000 W limit
    needs = [Need(f"d{i}", 20.0 + 7 * i, 5000, 3000, 100) for i in range(3)]
    allocs, _ = plan_charge(now, now + timedelta(hours=1), needs, slots, 1000)
    for t in {a.start for a in allocs}:
        assert sum(a.power_w for a in allocs if a.start == t) <= 1000
