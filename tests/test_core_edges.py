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


def test_energy_taken_in_unseen_costs_what_the_rest_did():
    """A battery offline while it charged, or a charge level misread as 0 %, is not given free energy (#726)."""
    from core.energy import Ledger
    led = Ledger()
    led.add("2026-12-01", "a", 0, 0, 0, 0, 0.07, 0, 1.0, 0.07)
    led.add("2026-12-01", "a", 0, 0, 0, 0, 0.07, 0, 9.0)                      # back online, 8 kWh fuller
    assert abs(led.stored_cost("a") - 0.07) < 1e-9
    led.add("2026-12-01", "a", 0, 0, 0, 0, 0.29, 0, 0.0)                      # a 0 % misread, and right again
    led.add("2026-12-01", "a", 0, 0, 0, 0, 0.29, 0, 9.0)
    assert abs(led.stored_cost("a") - 0.07) < 1e-9
    led.add("2026-12-01", "a", 0, 0, 0, 0, 0.29, 0, 4.0)                      # emptied unseen: the rest is no dearer
    assert abs(led.stored_cost("a") - 0.07) < 1e-9
    led.add("2026-12-01", "a", 1.0, 1.0, 0, 0, 0.29, 0, 4.95)                 # counted charging still adds its price and loss
    assert abs(led.stored_cost("a") - (4 * 0.07 + 0.29) / 4.95) < 1e-9
    big = Ledger()                                                            # 100 kWh: one whole per cent is 1 kWh
    big.add("2026-12-01", "b", 0, 0, 0, 0, 0.07, 0, 50.0, 0.07, 100.0)
    big.add("2026-12-01", "b", 0.02, 1.0, 0, 0, 0.07, 0, 51.0, None, 100.0)
    assert big.stored_cost("b") < 0.07


def _month_of_cycles(cap, every, idle_w=0.0, floor=0.1, power=2500, eff=0.85, days=20):
    """A battery charged each night and used each day, its level read every `every` half-minutes in whole per cents: what was
    spent on charging, what the ledger counted as cost, and what the energy still in it (beyond the first) had cost."""
    from core.energy import Ledger
    led, e, k = Ledger(), cap * 0.3, 0
    level = e
    for d in range(days):
        for s in range(0, 86400, 30):
            into = out = 0.0
            if s < 7 * 3600:
                into = power * 30 / 3.6e6 if e < cap * 0.95 else 0.0
            elif e > cap * floor:
                out = 500 * 30 / 3.6e6
            e = max(0.0, e + into * eff - out / eff - idle_w * 30 / 3.6e6)
            k += 1
            if k % every == 0:
                level = round(e / cap * 100) * cap / 100
            led.add(f"2026-01-{d + 1:02d}", "a", into, 1.0, out, 0.0, 0.13 if s < 7 * 3600 else 0.29, 0.0, level, 0.13, cap)
    kwh, avg = led.stores["a"]
    return sum(v["bought"] for v in led.days.values()), sum(v["cost"] for v in led.days.values()), kwh * avg - cap * 0.3 * 0.13


def test_a_level_read_slowly_does_not_multiply_the_cost_of_the_stored_energy():
    """Each pound spent on charging is counted once, however slowly the level follows (#1299)."""
    for cap, every in ((3.84, 40), (10, 40), (10, 10), (25, 1)):
        bought, cost, held = _month_of_cycles(cap, every)
        assert bought > 5 and abs(bought - cost - held) < 0.02 * bought, (cap, every, bought, cost, held)


def test_what_is_lost_as_a_battery_drains_flat_by_itself_is_a_cost():
    """No energy is left to carry what it had cost (#1300)."""
    bought, cost, held = _month_of_cycles(3.84, 1, idle_w=40)
    assert bought > 5 and abs(bought - cost - held) < 0.02 * bought, (bought, cost, held)
    from core.energy import Ledger
    led = Ledger()
    led.add("2026-01-01", "a", 0, 0, 0, 0, 0.10, 0, 0.4, 0.10, 4.0)
    led.add("2026-01-02", "a", 0, 0, 0, 0, 0.29, 0, 0.0, None, 4.0)            # flat by standby alone, nothing used
    assert abs(led.days["2026-01-02"]["cost"] - 0.04) < 1e-9 and led.days["2026-01-02"]["discharged"] == 0
    led.add("2026-01-03", "a", 0, 0, 0, 0, 0.29, 0, 0.0, None, 4.0)
    assert "2026-01-03" not in led.days                                        # counted once, not at every reading


def test_the_ledger_counts_on_while_the_level_stands_still_or_is_not_read():
    from core.energy import Ledger
    led = Ledger()
    led.add("2026-01-01", "a", 0, 0, 0, 0, 0.10, 0, 2.0, 0.10, 4.0)
    led.add("2026-01-01", "a", 0.5, 1.0, 0, 0, 0.10, 0, 2.0, None, 4.0)        # the level has not moved yet
    assert abs(led.stores["a"][0] - 2.5) < 1e-9 and abs(led.stored_cost("a") - 0.10) < 1e-9
    led.add("2026-01-01", "a", 0.5, 1.0, 0, 0, 0.10, 0, None, None, 4.0)       # nor is it read
    led.add("2026-01-01", "a", 5.0, 1.0, 0, 0, 0.10, 0, None, None, 4.0)       # never more than it can hold
    assert led.stores["a"][0] == 4.0
    led.add("2026-01-01", "a", 0, 0, 0.5, 0, None, 0, None, None, 4.0)         # no price known: followed all the same
    assert led.stores["a"][0] == 3.5
    led.forget(set())
    led.add("2026-01-01", "a", 0, 0, 0, 0, 0.20, 0, 2.0, 0.20, 4.0)            # another battery by that name begins afresh
    assert led.stores["a"] == [2.0, 0.20] and led._level["a"] == [2.0, 0.0, 0.0]


def test_how_far_a_level_may_be_from_what_was_counted_grows_with_what_went_through():
    """Since the level last changed, not in the last step alone (#1299): lost on the way it keeps its cost, else it came or went unseen."""
    from core.energy import Ledger

    def after(steps, level, start=5.0):
        led = Ledger()
        led.add("2026-01-01", "a", 0, 0, 0, 0, 0.10, 0, start, 0.10, 10.0)
        for into, out in steps:
            led.add("2026-01-01", "a", into, 1.0, out, 0, 0.10, 0, start, None, 10.0)
        led.add("2026-01-01", "a", 0, 0, 0, 0, 0.10, 0, level, None, 10.0)
        day = led.days["2026-01-01"]
        return led, round(day["bought"] + 0.10 * start - day["cost"] - led.stores["a"][0] * led.stores["a"][1], 6)
    assert after([(1.0, 0)] * 2, 4.9)[1] == 0.0                     # 2 kWh in, all of it lost: its cost stays
    assert after([(0, 1.0)] * 3, 3.2)[1] == 0.0                     # 3 kWh out, the level 1.2 kWh higher than that: still counting
    led, off = after([(0, 0.1)] * 3, 6.0)                           # hardly anything out, 1.3 kWh higher: charged unseen
    assert abs(led.stored_cost("a") - 0.10) < 1e-9 and off == -0.13
    led, _ = after([(1.0, 0)] * 2, 7.0)                             # (all of it arrived: counted from there afresh)
    led.add("2026-01-01", "a", 0, 0, 0, 0, 0.10, 0, 5.0, None, 10.0)
    assert abs(led.stored_cost("a") - 0.10) < 1e-9                  # 2 kWh gone with nothing counted: emptied unseen


def test_a_saved_cost_no_one_could_have_paid_is_put_right_once_at_the_start():
    """What a version before #1299 saved is not charged for weeks to come; a dear but possible one stays."""
    from core.energy import Ledger
    led = Ledger({}, {"a": [5.0, 900.0], "b": [5.0, 0.42], "c": [5.0, 900.0]})
    led.add("2026-01-01", "a", 0, 0, 1.0, 0, 0.29, 0, 4.0, 0.13, 10.0)
    led.add("2026-01-01", "b", 0, 0, 1.0, 0, 0.13, 0, 4.0, 0.13, 10.0)
    led.add("2026-01-01", "c", 0, 0, 1.0, 0, 0.29, 0, 4.0, None, 10.0)
    assert [round(led.stored_cost(d), 6) for d in "abc"] == [0.13, 0.42, 0.29]
    assert abs(led.days["2026-01-01"]["cost"] - 0.84) < 1e-9
    led.add("2026-01-01", "b", 0, 0, 0, 0, 0.001, 0, 4.0, 0.001, 10.0)         # a nearly free half-hour later on: not looked at again
    assert abs(led.stored_cost("b") - 0.42) < 1e-9


def test_stored_solar_can_count_at_what_exporting_it_would_have_earned():
    """Off it is free; on it costs the export price, and is never counted as bought (#1304)."""
    from core.energy import Ledger
    for solar_price, cost in ((0.0, 0.5 * 0.10), (0.15, 0.5 * 0.10 + 1.5 * 0.15)):
        led = Ledger()
        led.add("2026-06-01", "a", 0, 0, 0, 0, 0.10, 0.15, 0.0, 0.10, 10.0, solar_price)
        led.add("2026-06-01", "a", 2.0, 0.25, 0, 0, 0.10, 0.15, 2.0, 0.10, 10.0, solar_price)      # a quarter of it from the grid
        assert abs(led.stored_cost("a") - cost / 2) < 1e-9 and abs(led.days["2026-06-01"]["bought"] - 0.05) < 1e-9
        led.add("2026-06-01", "a", 0, 0, 2.0, 0, 0.30, 0.15, 0.0, 0.10, 10.0, solar_price)
        assert abs(led.saved("2026-06-01") - (2 * 0.30 - cost)) < 1e-9
        led.add("2026-06-01", "a", 0.02, 0, 0, 0, 0.30, 0.15, 0.02, 0.10, 10.0, solar_price)       # an empty battery's next energy: solar
        assert abs(led.stored_cost("a") - solar_price) < 1e-9


def test_charging_alone_costs_exactly_nothing():
    """The rounding of a division is no energy lost: a day of charging reads 0.00, never -0.00 (#1300)."""
    from core.energy import Ledger
    for i in range(200):
        led = Ledger()
        led.add("2026-01-01", "a", 0, 0, 0, 0, 0.30, 0, 6.0 + i / 97, 0.075, 10.0)
        for _ in range(3):
            led.add("2026-01-01", "a", 0.0667 + i / 1013, 1.0, 0, 0, 0.30, 0, 6.0 + i / 97, None, 10.0)
        assert led.days["2026-01-01"]["cost"] == 0.0 and led.saved("2026-01-01") == 0.0


def test_a_restart_while_power_is_nearly_free_keeps_what_the_stored_energy_cost():
    """Impossible is judged by what this home pays and saves, not by the price of one half-hour (#1299)."""
    from core.energy import Ledger

    for money in ({"bought": 1.2, "grid": 10.0}, {"value": 3.0, "discharged": 10.0}):
        for saved, kept in ((0.15, 0.15), (40.0, 0.004)):
            led = Ledger({"2026-12-01": money}, {"a": [5.0, saved]})
            led.add("2026-12-20", "a", 0, 0, 0, 0, 0.004, 0, 5.0, 0.004, 10.0)
            assert led.stored_cost("a") == kept, (money, saved)
    led = Ledger({"2026-12-01": {"bought": 9.0, "grid": 0.05}}, {"a": [5.0, 40.0]})       # (too little to say)
    led.add("2026-12-20", "a", 0, 0, 0, 0, 0.3, 0, 5.0, 0.1, 10.0)
    assert led.stored_cost("a") == 0.1
