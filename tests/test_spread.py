"""Spread charging (core/planner.py, #286): over half-hours of one price at an even, low power, not flat out at the start."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from core.planner import SPREAD_MARGIN, Need, plan_charge, power_now
from core.rates import Slot

UTC = timezone.utc
T0 = datetime(2026, 12, 5, 23, 30, tzinfo=UTC)


def slots(n, price=0.13, start=T0):
    return [Slot(start + timedelta(minutes=30 * i), start + timedelta(minutes=30 * (i + 1)), price) for i in range(n)]


def need(did="a", soc=50, cap=10000, maxw=4000, target=100, fixed=False):
    return Need(did, soc, cap, maxw, target, fixed, 1.0)


def test_off_charges_flat_out_first():
    allocs, unmet = plan_charge(T0, T0 + timedelta(hours=8), [need()], slots(16))
    assert not unmet and allocs[0].power_w == 4000 and len(allocs) == 3        # 5 kWh: two and a half half-hours


def test_spread_over_the_window_and_still_gets_there():
    allocs, unmet = plan_charge(T0, T0 + timedelta(hours=8), [need()], slots(16), spread=True)
    assert not unmet and len(allocs) == 15
    assert {a.power_w for a in allocs[:-1]} == {int(5000 * SPREAD_MARGIN / 8)}      # even, low, a little early
    assert sum(a.power_w * 0.5 for a in allocs) >= 4999


def test_spread_keeps_cheapest_tier_first_and_fixed_rate_batteries_whole():
    s = slots(4, 0.10) + slots(4, 0.30, T0 + timedelta(hours=2))
    allocs, unmet = plan_charge(T0, T0 + timedelta(hours=4), [need(soc=90), need("f", soc=90, maxw=1000, fixed=True)], s, spread=True)
    assert not unmet and all(a.price == 0.10 for a in allocs)
    assert {a.power_w for a in allocs if a.device_id == "f"} == {1000}
    assert max(a.power_w for a in allocs if a.device_id == "a") < 1000


def test_spread_tops_up_what_the_house_limit_held_back():
    # two batteries under a 3 kW limit: the even shares do not fit, so the rest is topped up in the same cheap tier
    s = slots(4, 0.10) + slots(4, 0.30, T0 + timedelta(hours=2))
    allocs, unmet = plan_charge(T0, T0 + timedelta(hours=4), [need("a", soc=60), need("b", soc=60, cap=5000)], s, ceiling_w=3000, spread=True)
    cheap = [a for a in allocs if a.price == 0.10]
    assert all(sum(a.power_w for a in cheap if a.start == x.start) <= 3000 for x in cheap)
    assert sum(a.power_w for a in cheap) == 4 * 3000          # the cheap tier is full before a dearer one is used
    assert len({(a.device_id, a.start) for a in allocs}) == len(allocs)      # top-ups merged into one allocation per slot
    assert not unmet


def test_spread_skips_a_need_already_met():
    allocs, unmet = plan_charge(T0, T0 + timedelta(hours=1), [need(soc=100), need("f", soc=100, fixed=True), need("s", maxw=20)],
                                slots(2), spread=True)
    assert allocs == [] and set(unmet) == {"s"}


def test_spread_a_fixed_rate_battery_too_big_for_the_house_limit_waits():
    allocs, unmet = plan_charge(T0, T0 + timedelta(hours=1), [need("f", fixed=True, maxw=4000)], slots(2), ceiling_w=3000, spread=True)
    assert allocs == [] and "f" in unmet


def test_spread_never_costs_more_than_flat_out_under_a_house_limit():
    # (#301) six cheap half-hours, two dear; a 1000 W house limit. Spread thin (about 733 W over all six), the battery whose
    # power can be set would leave no cheap half-hour with room for the fixed-rate battery's 800 W, which then charged at the
    # dear price. Flat out, the fixed one gets the sixth cheap half-hour: spread is not allowed to do worse than that.
    t0 = datetime(2026, 12, 5, 22, 0, tzinfo=timezone.utc)
    slots = [Slot(t0 + timedelta(minutes=30 * k), t0 + timedelta(minutes=30 * (k + 1)), 0.07 if k < 6 else 0.3) for k in range(8)]
    needs = [Need("c", 0, 2000, 800, 100, False, 1.0), Need("f", 80, 2000, 800, 100, True, 1.0)]
    end = t0 + timedelta(hours=4)
    flat, flat_un = plan_charge(t0, end, needs, slots, 1000)
    even, even_un = plan_charge(t0, end, needs, slots, 1000, spread=True)
    price = lambda al: sum(a.power_w * a.price for a in al) / sum(a.power_w for a in al)   # (all whole half-hours)
    assert not flat_un and not even_un
    assert all(a.price == 0.07 for a in flat) and all(a.price == 0.07 for a in even), even
    assert price(even) <= price(flat) + 1e-9
    assert plan_charge(t0, end, [Need("c", 100, 2000, 800, 100, False, 1.0)], slots, 1000, spread=True) == ([], {})   # nothing to buy


def _night(start, minutes, needs, price, limit, take, whole=False):
    """The plan asked again each minute, with what the batteries were told and took meanwhile: the power of each, minute by minute."""
    slots = [Slot(start + timedelta(minutes=30 * i), start + timedelta(minutes=30 * i + 30), price(start + timedelta(minutes=30 * i))) for i in range(40)]
    due, told = start + timedelta(minutes=minutes), []
    for k in range(take):
        now = start + timedelta(minutes=k, seconds=10)
        allocs, _ = plan_charge(now, due, needs, slots, limit, spread=True)
        p = {n.device_id: power_now(allocs, n.device_id, now) for n in needs}
        told.append(p)
        needs = [replace(n, soc=n.soc + p[n.device_id] / 60 * .92 / n.capacity_wh * 100, charging=p[n.device_id] > 0, set_w=p[n.device_id]) for n in needs]
    return told


def test_charging_that_was_started_goes_on():
    # the cheap hours are too few under the limit: 89 W in the dear ones before. Charging, "h" was put last in the cheap hours, the plan
    # cost 1.1 % more for it, and it was stopped; not charging, it was started again: at every cycle, all day (#1405)
    day = datetime(2027, 3, 8, 12, 30, tzinfo=timezone.utc)
    told = _night(day, 17 * 60, [Need("s", 57.0, 5000, 5000, 100), Need("h", 17.4, 15000, 2500, 100)], lambda t: .07 if t.date() != day.date() and t.hour * 60 + t.minute >= 30 else .3, 3000, 60)
    assert all(80 <= p["h"] <= 100 and p["s"] == 0 for p in told), told


def test_one_that_picks_its_own_rate_gets_its_half_hours_first():
    # its 2500 W fitted under the limit only where the others happened to leave all of a half-hour: the way was dropped, and all charged flat
    # out, then taken again, every few minutes (#1405)
    night = datetime(2027, 3, 9, 2, tzinfo=timezone.utc)
    told = _night(night, 210, [Need("a", 62.0, 10000, 2500, 90), Need("b", 54.0, 2000, 5000, 90), Need("c", 77.0, 2000, 2500, 90, fixed_rate=True)], lambda t: .07, 3000, 200)
    assert sum(bool(a[k]) != bool(b[k]) for a, b in zip(told, told[1:]) for k in "abc") <= 4
    assert all(p["a"] < 1500 for p in told[30:150]) and all(sum(p.values()) <= 3000 for p in told), told
