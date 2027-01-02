"""A grid reading brought up to date with what the batteries have done since (#739)."""
import random
from collections import deque

import pytest

from hp.core.grid_lag import BEHIND_S, KEEP_S, GridLag, meter_net_w
from hp.core.energy import EnergyMeter
from hp.core.meter import MeterReader
from hp.core.meters import combine
from hp.core.models import Actual
from hp.core.zero_import import setpoint


def on(w, pv=None):
    return Actual(online=True, power_w=w, pv_w=pv)


def test_what_passes_the_meter():
    assert meter_net_w(on(1000)) == 1000 and meter_net_w(on(-500, 300)) == -500
    assert meter_net_w(on(1000, 400)) == 600 and meter_net_w(on(300, 400)) == 0 and meter_net_w(Actual(online=True)) == 0


def test_reading_brought_up_to_date():
    lag = GridLag()
    assert lag.now_w(500, 30, 0) == 500                                  # no battery seen yet
    for t, w in ((0, 0), (10, -1000), (20, -1000)):
        lag.note(t, {"a": on(w), "gone": on(0)})
    assert lag.now_w(1000, 20, 20) == 0                                  # it has covered the whole 1000 W since
    assert lag.now_w(1000, 15, 20) == 500                                # (half way there when it was read)
    assert lag.now_w(1000, 99, 20) == 0                                  # older than anything seen: from the first
    assert lag.now_w(1000, None, 20) == lag.now_w(1000, 0, 20) == 1000 and lag.now_w(None, 20, 20) is None
    assert lag.now_w(1000, 10, 20, 10) == 500                            # an average over 0..10 s
    assert lag.now_w(1000, 0, 20, 20) == pytest.approx(750)              # over 0..20 s
    lag.note(30, {"a": Actual(online=False)})                            # not read: no change is known of
    assert lag.now_w(1000, 30, 30) == 1000 and not lag._seen
    lag.note(40, {"a": on(5)})
    lag.note(5000, {"a": on(7)})
    assert len(lag._seen["a"]) == 1                                      # only the last minutes are kept


def test_power_as_old_as_the_reading_is_from_the_same_moment():
    """EcoFlow's cloud gives the grid and the battery's power in one message: nothing has changed between the two (#741)."""
    lag = GridLag()
    lag.note(0, {"a": on(0), "b": on(0)})
    for t in (30, 40, 50):                                               # one message of 25 s, seen again each cycle
        lag.note(t, {"a": on(-1000), "b": on(-10 * t)}, {"a": t - 25.0})
        assert len(lag._seen["a"]) == 2
    assert lag.now_w(200, 25, 50) == 200 - 250                           # only the other one's change since is added
    lag.note(60, {"a": on(-1000), "b": on(-500)}, {"a": 35.0})
    assert lag.now_w(200, 0, 60) == 200 and lag.now_w(200, 5, 60) == 200   # a meter newer than its power: nothing known to add


def swing(every, counter=False):
    """An hour of a battery following a meter that reads every so often: the energy imported and exported (kWh)."""
    rnd = random.Random(1)
    lag, reader = GridLag(), MeterReader()
    p = taken = 0.0
    shown = (0.0, 0.0)
    imp = exp = c_imp = c_exp = 0.0
    target, load = 0, 1000.0
    for t in range(3600):
        if rnd.random() < 1 / 600:
            load = rnd.choice([400, 1000, 1800, 2500])
        p += max(-1500, min(1500, target - p)) / 4
        g = load - p
        imp, exp = imp + max(g, 0) / 3.6e6, exp + max(-g, 0) / 3.6e6
        if t % every == 0:
            taken, shown = t, (g, 0.0)
            c_imp, c_exp = round(imp, 3), round(exp, 3)
        if t % 10 == 5:
            lag.note(t, {"a": on(-p)})
            age, span, w = t - taken, 0.0, shown[0]
            if counter:
                i, e = reader.read("imp", str(c_imp), "kWh", t), reader.read("exp", str(c_exp), "kWh", t)
                if i is None or e is None:
                    continue
                w = i - e
                age, span = max((x for k in ("imp", "exp") if (x := reader.window(k, t))), key=lambda x: x[1], default=(0, 0))
            target = setpoint(lag.now_w(w, age, t, span), p, 0, 3000, 3000, int(target))
    return imp + exp


def test_a_battery_that_has_reported_nothing_new_for_long():
    """An idle battery's power entity may not report for hours: its last reading still stands (#741)."""
    g = GridLag()
    for now in (1000.0, 1000.0 + KEEP_S * 2, 1000.0 + KEEP_S * 9):
        g.note(now, {"a": on(-300.0)}, {"a": now - 990.0})
        assert g.now_w(500.0, 30.0, now) == 500.0


@pytest.mark.parametrize("every,counter,most", [(10, False, 0.12), (30, False, 0.12), (60, False, 0.15), (60, True, 0.9), (30, True, 0.9)])
def test_a_slow_meter_does_not_make_the_battery_swing(every, counter, most):
    assert swing(every, counter) < most                                  # (30 s: 1.0 kWh before, 60 s: 1.6)


def test_counter_window():
    r = MeterReader()
    assert r.window("imp", 0) is None
    r.read("imp", "10", "kWh", 0)
    assert r.window("imp", 5) is None                                    # no power yet
    r.read("imp", "10.1", "kWh", 90)
    assert r.window("imp", 100) == (10, 90)
    assert r.window("imp", 90 + 181) is None                             # still for two steps: 0 W, said of now


def test_a_reading_no_home_could_have_is_no_reading():
    """Counted once, it would stay in the lifetime totals for good (#744)."""
    r = MeterReader()
    assert r.read("g", "-1e12", "W", 0) is None and r.read("g", "250", "kW", 1) is None and r.read("g", "3000", "W", 2) == 3000
    r.read("c", "10", "kWh", 0)
    assert r.read("c", "9000010", "kWh", 10) is None and round(r.read("c", "9000010.01", "kWh", 20)) == 3600        # a counter that leapt
    m = {"meter_id": "m", "name": "M", "channels": [{"key": "a", "role": "grid"}, {"key": "b", "role": "solar"}]}
    got = combine(m, {"a": 2.0**31, "b": 500.0})
    assert got.grid_w is None and got.solar_w == 500 and got.missing == ("grid",)
    e = EnergyMeter()
    e.add("grid", 0, 1000.0)
    assert e.add("grid", 60, 1e12) == (0.0, 0.0) and e.add("grid", 120, 1000.0) == (0.0, 0.0)
    assert round(e.add("grid", 180, 1000.0)[0], 4) == round(1 / 60, 4)


def _learnt(late_s, source="m", swing=1500, own=False, noise=60, cycles=60, age=0.0):
    """A home read every 10 s for `cycles`, its meter `late_s` behind what its time says; what is learnt of that."""
    import random
    r, g, power, seen = random.Random(3), GridLag(), {}, []
    for k in range(cycles):
        t = 10.0 * k
        house = 500 + r.uniform(-noise, noise) + (1500 if 20 <= k % 40 < 26 else 0)
        power[t] = -(power_before if own else 0.0) if own and k else float(swing if k % 5 < 2 else 0)
        power_before = house
        seen.append((t, house + power[t]))
        g.note(t, {"a": Actual(online=True, power_w=power[t])})
        read = [w for at, w in seen if at <= t - late_s - age]
        if read:
            g.learn(source, read[-1], age, t)
    return g


def test_how_late_a_meter_is_is_found_out_from_what_the_batteries_do():
    """A sensor that passes on what its meter showed a little earlier: with the wrong delay the house's own use would jump
    about each time a battery changes (#823)."""
    assert [_learnt(s).delay_s for s in (0, 10, 20, 30)] == [0.0, 10.0, 20.0, 30.0]
    assert _learnt(10, age=10.0).delay_s == 10.0                      # on top of the age it does say
    assert _learnt(10, swing=100).delay_s == 0.0                      # too little to tell by
    assert _learnt(0, own=True).delay_s == 0.0                        # a battery following the house itself, a prompt meter
    assert _learnt(10, cycles=6).delay_s == 0.0                       # not yet sure
    g = _learnt(10)
    g.note(600.0, {"a": Actual(online=True, power_w=2000.0)})
    assert g.now_w(500.0, None, 600.0) == 500.0 + 2000.0 - g._at(g._seen["a"], 590.0)
    assert g.now_w(500.0, 0.0, 600.0, 60.0) == 500.0 + 2000.0 - g._mean(g._seen["a"], 540.0, 600.0)      # an average: as it was
    g.learn("m", None, 0.0, 610.0)
    assert g.delay_s == 10.0
    g.learn("m", 500.0, 0.0, 610.0, 300.0)
    assert g.delay_s == 10.0
    g.learn("another meter", 500.0, 0.0, 610.0)
    assert g.delay_s == 0.0


def test_what_a_delay_must_do_to_be_taken():
    """Clearly better than the one in use, and the batteries must explain the jumps with it, those of the last while (#1399)."""
    def after(wrong, jumps, own=0.0):
        g = GridLag()
        g._swings, g._jumps, g._last = 10, jumps, (0.0, 0.0, dict.fromkeys(g._wrong, 0.0))
        g._wrong.update(dict.fromkeys(g._wrong, 9000.0))
        g._wrong.update(wrong)
        g._seen = {"a": deque([(0.0, 400.0)])}       # (the same for every delay)
        g._compare(10.0, 400.0 + own)
        return g.delay_s
    assert after({0.0: 1000.0, 10.0: 100.0}, 1000.0) == 10.0
    assert after({0.0: 1000.0, 10.0: 600.0}, 5000.0) == 0.0                     # better, not clearly
    assert after({0.0: 3000.0, 10.0: 1000.0}, 700.0) == 0.0                     # with no battery at all it would fit as well
    assert after({0.0: 3000.0, 10.0: 500.0}, 1000.0) == 10.0 and after({0.0: 3000.0, 10.0: 855.0}, 600.0) == 0.0      # (older jumps count, less and less)
    g = GridLag()
    for k in range(200):                                                        # told this and that by a meter in time, then on its own control
        gives = (1500.0 if k % 7 < 3 else 0.0) if k < 100 else min(5000.0, 7000.0 if k // 20 % 2 else 400.0)
        g.note(10.0 * k, {"a": on(-gives)})
        g.learn("m", (500.0 if k < 100 else 7000.0 if k // 20 % 2 else 400.0) - gives, 0.0, 10.0 * k)
        assert g.delay_s == 0.0, k


@pytest.mark.parametrize("jumps", [[2500] * 6, [7000] * 6, [300, 400, 300, 400, 300, 6000], [2500, 2500, 2500, 2500, 7000, 300, 7000]])
def test_a_jump_a_battery_covers_at_once_tells_nothing_about_the_meter(jumps):
    """A meter in time, a battery on its own control: the reading stays at 0 when a heat pump comes on, and is taken as it is (#1399)."""
    lag, t, use = GridLag(), 0.0, 400.0
    for n, w in enumerate(jumps * 2):
        use = 400.0 if n % 2 else 400.0 + w
        for _ in range(45):
            t += 10
            gives = min(use, 5000.0)
            lag.note(t, {"b": on(-gives)})
            lag.learn("m", use - gives, 0.0, t)
            assert lag.now_w(use - gives, 0.0, t) == use - gives and lag.delay_s == 0.0, (n, t, lag.delay_s)


@pytest.mark.parametrize("read,told,itself,now", [
    (0, 0, -2500, 0), (0, 0, 2500, 0),                       # the house's use jumped, and it covers that: no export, no import
    (10, 0, -2500, 0), (-10, 0, 2500, 0),
    (0, 1000, -1000, 0), (0, -1000, 1000, 0),                # it makes up for another one that was told something
    (2500, 0, -2500, 0), (2500, 0, -1000, 1500), (-2500, 0, 1000, -1500),        # it follows slowly: what the meter saw it is now giving
    (5000, 0, 3000, 5000), (-3000, 0, -500, -3000),          # never more than the meter has shown
    (200, 1000, 0, 1200)])
def test_what_a_battery_on_its_own_control_did(read, told, itself, now):
    """It answers the house, and is no reason to believe in an export the meter has not shown (#1401)."""
    g = GridLag()
    g.note(0.0, {"own": on(0), "ours": on(0)}, own={"own"})
    g.note(30.0, {"own": on(itself), "ours": on(told)}, own={"own"})
    assert g.now_w(read, 30.0, 30.0) == now
    assert g.now_w(read, 0.0, 30.0) == read                  # read just now: as it is


def test_what_two_on_their_own_control_did_counts_together():
    g = GridLag()
    g.note(0.0, {"a": on(0), "b": on(0)}, own=("a", "b"))
    g.note(30.0, {"a": on(-400), "b": on(-500)}, own=("a", "b"))
    assert g.now_w(1000.0, 30.0, 30.0) == 100 and g.now_w(700.0, 30.0, 30.0) == 0


@pytest.mark.parametrize("says_ac", [False, True])
def test_a_battery_with_its_own_panels_does_not_swing_with_a_slow_meter(says_ac):
    """2.5 kW of its own sun, a house of 500 W then 1,200 W, a reading every 30 s and a decision every 10 s: charging more from
    the panels leaves less for the house, and the meter's next reading shows it (#1034)."""
    lag, p, pv, sets, reading = GridLag(), 0.0, 2500.0, [], (0.0, 0.0)
    for k in range(60):
        t, house = 10.0 * k, 500.0 if k < 30 else 1200.0
        if k % 3 == 0:
            reading = (t, house - (pv - p))
        lag.note(t, {"a": Actual(online=True, power_w=p, pv_w=pv, ac_w=pv - p if says_ac else None)})
        new = p - lag.now_w(reading[1], t - reading[0], t)                 # keep the grid at 0
        if abs(new - p) > 1:
            sets.append(round(new))
        p = new
    assert sets == [2000, 1300]


def late(meter_s, battery_s, minutes=60):
    """A battery that follows a meter whose reading is later than it says, its own reading known to be late: how far the grid is
    from 0 on average (W), and what was found out of the meter's delay."""
    rnd = random.Random(3)
    lag, load, p, target, told, off = GridLag(), 1000.0, 0.0, 0, {}, []
    grids, powers = [], []
    for k in range(minutes * 6):
        t = k * 10.0
        if rnd.random() < 1 / 20:
            load = rnd.choice([400.0, 1000.0, 1800.0, 2500.0])
        grids.append(load - p)
        powers.append(p)
        seen = powers[max(0, k - int(battery_s // 10))]
        lag.note(t, {"a": on(-seen)}, {"a": battery_s})
        g = grids[max(0, k - int(meter_s // 10))]
        lag.learn("m", g, 0.0, t)
        new = setpoint(lag.now_w(g, 0.0, t, told=told), seen, 0, 3000, 3000, int(target))
        if new != target:
            told["a"] = t
        p = target = new
        off.append(abs(load - p))
    return sum(off[60:]) / len(off[60:]), lag.delay_s


@pytest.mark.parametrize("meter_s,battery_s", [(0, 0), (0, 10), (0, 20), (10, 0), (10, 10), (10, 20), (20, 10), (20, 20)])
def test_a_battery_read_later_than_the_meter_does_not_swing(meter_s, battery_s):
    """Its last order was in the meter's reading and not in its own: taken back, and given again, for good (#1352)."""
    off, delay = late(meter_s, battery_s)
    assert off < 130, off
    assert delay == meter_s                                              # found out with late readings of the battery too


def test_which_earlier_reading_is_used():
    lag = GridLag()
    for t, g in ((0, 900.0), (10, 800.0), (20, 100.0)):
        lag.note(t, {"a": on(-700.0), "b": on(-10.0 * t)}, {"a": t - 10.0 if t > 10 else 0.0})
        lag.learn("m", g, 0.0, t)
    assert lag.now_w(100.0, 0.0, 20) == lag.now_w(100.0, 0.0, 20, told={}) == 100.0
    assert lag.now_w(100.0, 0.0, 20, told={"a": 9.0}) == 100.0           # told before its reading: that shows it already
    assert lag.now_w(100.0, 0.0, 20, told={"a": 15.0}) == 800.0 - 100.0  # that moment's, and what the other has done since
    assert lag.now_w(100.0, 0.0, 20, 10.0, told={"a": 15.0}) == 100.0 - 50.0          # an average over a while: as before
    lag.note(20 + BEHIND_S, {"a": on(-700.0), "b": on(-200.0)}, {"a": 10 + BEHIND_S})
    assert lag.now_w(100.0, 0.0, 20 + BEHIND_S, told={"a": 15.0}) == 100.0            # it says nothing any more: not waited for
    new = GridLag()
    new.note(20, {"a": on(-700.0)}, {"a": 10.0})
    assert new.now_w(100.0, 0.0, 20, told={"a": 15.0}) == 100.0          # no reading of that moment
    for t, g in ((0, 900.0), (10, 800.0), (20, 100.0)):
        new.learn("m", g, 0.0, t)
    new._seen.clear()
    new.note(20, {"a": on(-700.0)}, {"a": 20.0})
    new.delay_s = 10.0
    assert new.now_w(100.0, 0.0, 20, told={"a": 5.0}) == 800.0           # the one that says 10 s is from 0 s


def test_a_sum_below_zero_is_taken_off_what_follows():
    """The house's use, worked out from readings of two moments: as much too high when a load goes on as too low when it goes off (#1354)."""
    m, t, house = EnergyMeter(), 0.0, 0.0
    for k in range(360):                                                 # 500 W, and a load of 1.7 kW on for 20 s of every 40
        w = (500.0, 500.0, 2200.0, 2200.0)[k % 4] + (0.0, -1800.0, 0.0, 1800.0)[k % 4]
        was = m.get("load_in")
        house += m.add("load", t, w, net=True)[0]
        assert m.get("load_in") >= was and m.get("load_out") == 0.0      # a counter that never goes down
        t += 10
    assert house == pytest.approx(1.35, abs=0.02) and house == pytest.approx(m.get("load_in"))      # an hour at 1350 W on average
    for _ in range(360):                                                 # a meter set up wrongly: no debt without end
        t += 10
        m.add("load", t, -3000.0, net=True)
    before = m.get("load_in")
    for _ in range(30):
        t += 10
        m.add("load", t, 3000.0, net=True)
    assert m.get("load_in") - before == pytest.approx(3.0 * 290 / 3600 - 0.05, abs=0.001)
    m.add("load", t + 10, -9000.0, net=True)
    m.add("load", t + 20, -9000.0, net=True)
    m.forget("load")
    m.add("load", t + 30, 3600.0, net=True)
    assert m.add("load", t + 40, 3600.0, net=True)[0] == pytest.approx(0.01)          # begun afresh: nothing owed


@pytest.mark.parametrize("age", [0.0, 130.0, 600.0, 5000.0])
def test_a_reading_minutes_old_is_taken_as_it_comes(age):
    """A cloud's meter figure can be many minutes late (#1352)."""
    lag = GridLag()
    for k in range(30):
        t = 10000.0 + k * 10
        lag.note(t, {"a": on(-100.0 * k)})
        lag.learn("m", 500.0 + k, age, t)
        assert lag.now_w(500.0, age, t, told={"a": t - 5}) is not None and len(lag._grids) <= 2 * BEHIND_S / 10 + 2 and len(lag._new) <= 1
