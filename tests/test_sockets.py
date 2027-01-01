"""Sockets (core/sockets.py): checking what is stored, reading a socket's figure, the Flow chart's branches and the day log."""
import pytest

from core.serde import ValidationError
from core.models import Actual, backup_port_w
from core.sockets import STALE_S, SocketLog, branch_key, branches, clash, port_estimates, socket_from_dict, socket_watts


def sock(sid="kettle", **kw):
    return socket_from_dict({"socket_id": sid, "name": kw.pop("name", sid.title()), "entity": kw.pop("entity", f"sensor.{sid}_power"), **kw})


def test_a_socket_is_checked_and_tidied():
    s = socket_from_dict({"socket_id": "dish", "name": "  Dishwasher ", "entity": "sensor.dish_power", "invert": "on",
                          "group": " Kitchen ", "icon": "mdi:dishwasher", "feeds_battery": "false", "junk": 1})
    assert s == {"socket_id": "dish", "name": "Dishwasher", "entity": "sensor.dish_power", "invert": True, "group": "Kitchen",
                 "icon": "mdi:dishwasher", "feeds_battery": False, "parent": ""}
    assert socket_from_dict({"socket_id": "lamp", "name": "Lamp", "entity": "sensor.lamp_power", "parent": " Garage X1 "})["parent"] == "Garage X1"


@pytest.mark.parametrize("raw, words", [
    (None, "not valid"),
    ({"socket_id": "Bad Id", "name": "x", "entity": "sensor.x"}, "id"),
    ({"socket_id": "x", "name": "", "entity": "sensor.x"}, "name"),
    ({"socket_id": "x", "name": "x" * 81, "entity": "sensor.x"}, "too long"),
    ({"socket_id": "x", "name": "x", "entity": ""}, "pick the sensor"),
    ({"socket_id": "x", "name": "x", "entity": "switch.kettle"}, "not a Home Assistant sensor"),
    ({"socket_id": "x", "name": "x", "entity": ["sensor.x"]}, "not valid"),
    ({"socket_id": "x", "name": "x", "entity": "sensor.x", "icon": "kettle"}, "icon"),
    ({"socket_id": "x", "name": "x", "entity": "sensor.x", "parent": 3}, "battery"),
    ({"socket_id": "x", "name": "x", "entity": "sensor.x", "parent": "b" * 201}, "too long"),
])
def test_a_damaged_socket_is_refused_with_words_for_the_user(raw, words):
    with pytest.raises(ValidationError, match=words):
        socket_from_dict(raw)


def test_a_sensor_used_for_something_else_cannot_be_a_socket():
    s = sock("kettle")
    assert clash(s, {"sensor.kettle_power": "smart meter House"}) == "sensor.kettle_power is already used by smart meter House"
    assert clash(s, {"sensor.other": "x"}) is None


@pytest.mark.parametrize("w, invert, want, bad", [
    (None, False, None, None),
    (float("nan"), False, None, None),
    (1200.0, False, 1200.0, None),
    (-1200.0, True, 1200.0, None),          # a plug that reads negative while drawing, Reverse ticked
    (-8.0, False, 0.0, None),               # a little below 0 at rest: nothing drawn
    (-300.0, False, None, "Reverse"),       # clearly negative: the wrong way round, not a figure
    (1200.0, True, None, "Reverse"),        # Reverse ticked on one that reads the right way
    (90_000.0, False, None, "more than a socket"),
])
def test_a_sockets_reading(w, invert, want, bad):
    got, why = socket_watts(w, invert)
    assert got == want
    assert (why is None) if bad is None else (bad in why)


def test_flow_branches_are_each_socket_by_name_with_its_location_and_the_rest_is_unallocated():
    socks = [sock("kettle", group="Kitchen"), sock("toaster", group="kitchen"), sock("tv"), sock("ebike", feeds_battery=True),
             sock("lamp")]
    readings = {"kettle": {"w": 2000.0}, "toaster": {"w": 800.0}, "tv": {"w": 120.0}, "ebike": {"w": 300.0},
                "lamp": {"w": 40.0, "stale": True}}
    f = branches(socks, readings, 3500.0)
    by = {b["key"]: b for b in f["branches"]}
    assert set(by) == {"s:kettle", "s:toaster", "s:tv", "s:lamp"}          # the battery's charger is not the house's use
    assert by["s:kettle"]["w"] == 2000.0 and by["s:kettle"]["name"] == "Kettle" and by["s:kettle"]["group"] == "Kitchen"
    assert by["s:toaster"]["w"] == 800.0 and by["s:toaster"]["group"] == "kitchen" and by["s:tv"]["group"] == ""
    assert by["s:lamp"]["w"] is None                                        # an old reading is not "now"
    assert f["measured_w"] == 2920.0 and f["other_w"] == 580.0 and not f["over"]


def test_sockets_on_a_batterys_backup_sockets_hang_off_that_battery_and_are_not_the_houses_use():
    socks = [sock("fridge", parent="garage"), sock("freezer", parent="garage", group="Cold"), sock("chest", parent="garage", group="cold"),
             sock("lamp", parent="shed"), sock("tv")]
    f = branches(socks, {"fridge": {"w": 100.0}, "freezer": {"w": 60.0}, "chest": {"w": 40.0}, "lamp": {"w": 10.0}, "tv": {"w": 90.0}}, 1000.0)
    by = {b["key"]: b for b in f["branches"]}
    assert set(by) == {"b:garage:s:fridge", "b:garage:s:freezer", "b:garage:s:chest", "b:shed:s:lamp", "s:tv"}
    assert by["b:garage:s:freezer"]["w"] == 60.0 and by["b:garage:s:freezer"]["parent"] == "garage" and by["s:tv"]["parent"] == ""
    assert f["measured_w"] == 90.0 and f["other_w"] == 910.0, "the house's sockets only: not those on a battery's backup port"
    assert not branches(socks[:4], {"fridge": {"w": 3000.0}}, 500.0)["over"], "a big load on a backup port is no 'too much'"
    assert branch_key(sock("tv", group="Lounge")) == "s:tv" and branch_key(sock("tv", parent="g", group="Lounge")) == "b:g:s:tv"


def test_unallocated_is_the_whole_house_when_no_socket_measures_the_house():
    f = branches([sock("ebike", feeds_battery=True)], {"ebike": {"w": 300.0}}, 1200.0)
    assert f["branches"] == [] and f["measured_w"] == 0.0 and f["other_w"] == 1200.0


def test_flow_other_never_below_zero_and_says_when_the_sockets_add_up_to_more():
    f = branches([sock("a"), sock("b")], {"a": {"w": 2000.0}, "b": {"w": 1500.0}}, 3000.0)
    assert f["other_w"] == 0.0 and f["over"]
    f = branches([sock("a")], {"a": {"w": 3020.0}}, 3000.0)
    assert f["other_w"] == 0.0 and not f["over"]                            # readings a moment apart: not "too much"
    f = branches([sock("a")], {}, None)
    assert f["other_w"] is None and f["branches"][0]["w"] is None


def test_the_day_log_keeps_energy_and_cost_per_half_hour():
    log = SocketLog()
    log.add("2026-12-01", 0, "kettle", 0.5, 0.30)
    log.add("2026-12-01", 0, "kettle", 0.25, None)                         # no price known for this part
    log.add("2026-12-01", 47, "kettle", 0.25, 0.10)
    log.add("2026-12-01", 48, "kettle", 1.0, 0.1)                          # not a half hour: ignored
    log.add("2026-12-01", 3, "kettle", -1.0, 0.1)                          # nothing drawn: ignored
    v = log.view("kettle", "2026-12-01", 10.0)
    assert v["today_kwh"] == 1.0 and v["share"] == 0.1 and v["today_cost"] == round(0.15 + 0.025, 2)
    half = SocketLog({"2026-12-01": {"tv": {"kwh": [2.0] + [0.0] * 47, "cost": 0.3, "priced": 1.0}}})
    assert half.view("tv", "2026-12-01", None)["cost_part"] == 0.5
    assert v["cost_part"] == 0.75 and v["slots"][0] == 0.75 and v["slots"][47] == 0.25
    assert len(v["days"]) == 7 and v["days"][-1] == {"day": "2026-12-01", "kwh": 1.0}
    assert v["days"][0] == {"day": "2026-11-25", "kwh": 0.0}
    assert log.view("tv", "2026-12-01", 10.0)["today_cost"] is None
    assert log.view("kettle", "2026-12-01", 0.0)["share"] is None           # no house figure: no share


def test_the_day_log_is_saved_restored_and_trimmed():
    log = SocketLog()
    for d in range(1, 41):
        log.add(f"2026-11-{d:02d}" if d <= 30 else f"2026-12-{d - 30:02d}", 10, "a", 0.1 * d, 0.2)
    again = SocketLog(log.dump())
    assert len(again.days) == 35 and min(again.days) == "2026-11-06"
    assert again.view("a", "2026-12-10", None)["today_kwh"] == 4.0
    assert len(again.view("a", "2026-12-10", None)["days"]) == 7
    again.forget("a")
    assert again.day("2026-12-10", "a") is None


def test_a_damaged_saved_log_is_read_as_far_as_it_can_be():
    log = SocketLog({"2026-12-01": {"a": {"kwh": [1] * 48, "cost": "x"}, "b": {"kwh": [1] * 3}, "c": "junk"}, "bad": [],
                     "2026-12-02": {"a": {"kwh": [float("nan")] + [-1] * 47, "cost": 2, "priced": 1}}})
    assert set(log.days["2026-12-01"]) == {"a"} and log.days["2026-12-01"]["a"]["cost"] == 0.0
    assert sum(log.days["2026-12-02"]["a"]["kwh"]) == 0.0


def test_a_week_is_the_calendar_days_even_with_nothing_recorded_on_some():
    log = SocketLog()
    log.add("2026-11-20", 0, "a", 1.0, None)       # Home Assistant stopped from the 21st to the 29th
    log.add("2026-11-30", 0, "a", 2.0, None)
    log.add("2026-12-01", 0, "a", 3.0, None)
    days = log.view("a", "2026-12-01", None)["days"]
    assert [d["day"] for d in days] == ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01"]
    assert [d["kwh"] for d in days] == [0.0] * 5 + [2.0, 3.0]


def test_a_cost_below_0_with_negative_prices_survives_a_restart():
    log = SocketLog()
    log.add("2026-12-01", 3, "a", 1.0, -0.10)
    log.add("2026-12-01", 4, "a", 1.0, 0.05)
    assert log.view("a", "2026-12-01", None)["today_cost"] == -0.05
    assert SocketLog(log.dump()).view("a", "2026-12-01", None)["today_cost"] == -0.05


def test_old_after_an_hour():
    assert STALE_S == 3600


def test_sockets_on_a_backup_port_with_no_reading_have_what_the_port_gives():
    """#556: a socket's sensor unavailable made the Flow chart show its power going into the house."""
    a, b, c = ({"socket_id": i, "name": i, "parent": "bat"} for i in "abc")
    off, stale = {"w": None}, {"w": 500.0, "stale": True}
    est = lambda socks, readings, port, last={}, usual={}: port_estimates(socks, readings, {"bat": port}, last, usual)  # noqa: E731
    assert est([a], {"a": off}, 330.0) == {"a": 330.0} and est([a], {}, 330.0) == {"a": 330.0} and est([a], {"a": stale}, 330.0) == {"a": 330.0}
    assert est([a, b], {"a": {"w": 100.0}, "b": off}, 330.0) == {"b": 230.0}                  # what the other one does not draw
    assert est([a, b], {"a": {"w": 400.0}, "b": off}, 330.0) == {"b": 0.0}                    # (never below 0)
    assert est([a, b], {"a": {"w": 100.0}, "b": {"w": 5.0}}, 330.0) == {}                     # both read: as they read
    # two or more: by what each last drew, else usually draws, else equally; it always adds up to the port's
    assert est([a, b], {}, 300.0, {"a": 100.0}, {"a": 1.0, "b": 50.0}) == {"a": 200.0, "b": 100.0}
    assert est([a, b], {}, 300.0) == {"a": 150.0, "b": 150.0} == est([a, b], {}, 300.0, {"a": 0.0, "b": 0.0})
    assert est([a, b, c], {}, 300.0, {"a": 100.0, "b": 50.0}) == {"a": pytest.approx(400 / 3), "b": pytest.approx(200 / 3), "c": pytest.approx(100)}
    # the battery does not say what its port gives: the last reading, where there is a recent one
    assert est([a, b], {}, None, {"a": 80.0}, {"b": 50.0}) == {"a": 80.0}
    # not on a battery read now, or feeding one: left alone
    assert port_estimates([{**a, "parent": ""}, {**b, "parent": "gone"}, {**c, "feeds_battery": True}], {}, {"bat": 300.0}, {"a": 5.0}, {}) == {}
    f = branches([a, b], {"b": {"w": 100.0}}, 1000.0, {"a": 230.04})
    assert [(x["w"], x.get("est")) for x in f["branches"]] == [(230.0, True), (100.0, None)] and f["measured_w"] == 0 and f["other_w"] == 1000


def test_what_a_battery_says_its_backup_port_gives():
    def say(**kw):
        return backup_port_w(Actual(online=True, **kw))
    assert say(eps_w=360.0, power_w=-330.0, ac_w=330.0) == 360 and say(eps_w=-5.0) == 0 and say(outlets_w=238.4) == 238.4
    # a STREAM 5000: what its battery and solar put out beyond its grid side; not while it takes power in
    assert say(ac_port_apart=True, ac_w=0.0, power_w=-40.0, pv_w=0.0) == 40 and say(ac_port_apart=True, ac_w=300.0, power_w=-100.0, pv_w=250.0) == 50
    assert say(ac_port_apart=True, ac_w=-900.0, power_w=800.0) is None and say(ac_w=100.0, power_w=-100.0) is None and say(ac_port_apart=True, ac_w=0.0) is None


def test_a_sockets_usual_power():
    log = SocketLog()
    assert log.usual_w("a") is None
    log.add("2026-12-14", 0, "a", 1.2, None)
    log.add("2026-12-15", 5, "a", 3.6, None)
    assert log.usual_w("a") == pytest.approx(100) and log.usual_w("b") is None


def test_a_steady_load_that_went_quiet_is_counted_once_its_next_reading_comes():
    """#872: a plug that sends only changes says nothing for hours at a steady 110 W; past the hour nothing was counted."""
    from core.sockets import STEADY_MAX_S, SteadyGaps

    g = SteadyGaps()
    for i in range(361):                                        # an hour, 10 s apart, over two half-hours at two prices
        g.hold("p", 110.0, i * 10.0, "2026-12-25", 28 + (i > 180), 0.28 if i <= 180 else 0.14)
    parts = g.settle("p", 103.0)
    assert [(p[0], p[1], p[3]) for p in parts] == [("2026-12-25", 28, 0.28), ("2026-12-25", 29, 0.14)]
    assert sum(p[2] for p in parts) == pytest.approx(0.110) and g.settle("p", 103.0) == [], "once only"
    for after, counted in ((0.0, 1), (300.0, 1), (None, 0)):     # switched off now, something else, or gone unavailable
        g.hold("p", 110.0, 0.0, "d", 1, None)
        g.hold("p", 110.0, 10.0, "d", 1, None)
        assert len(g.settle("p", after)) == counted, after
    g.hold("p", 20.0, 0.0, "d", 1, None)
    g.hold("p", 20.0, 3000.0, "d", 1, None)                      # HomePower itself stood still: never counted across
    g.hold("p", 20.0, 3010.0, "d", 1, None)
    assert sum(p[2] for p in g.settle("p", 28.0)) == pytest.approx(20 * 10 / 3.6e6)
    for after, kwh in ((110.0, 1.2), (0.0, 0.0)):                 # 17 hours: 12 at most, and only for about the same power
        for i in range(int(STEADY_MAX_S / 60) + 300):
            g.hold("p", 100.0, i * 60.0, "d", 1, None)
        assert sum(p[2] for p in g.settle("p", after)) == pytest.approx(kwh), after
    g.hold("p", 100.0, 0.0, "d", 1, None)
    g.forget("p")
    assert g.settle("p", 100.0) == []


def test_a_plug_gone_for_a_moment_keeps_the_energy_held_back():
    """Its broker restarted: back within minutes at about the same power, it was alive all along (#1306)."""
    from core.sockets import SteadyGaps

    for back_s, w, kwh in ((20, 104.0, 0.1222), (300, 110.0, 0.13), (301, 110.0, 0.0), (20, 0.0, 0.0), (20, 200.0, 0.0), (None, 110.0, 0.0)):
        g = SteadyGaps()
        for i in range(361):
            g.hold("p", 120.0, i * 10.0, "d", 1, 0.2)
        for s in (5.0, 10.0, 20.0):
            assert g.settle("p", None, 3600.0 + s) == []
        got = sum(p[2] for p in g.settle("p", w, None if back_s is None else 3600.0 + back_s))
        assert got == pytest.approx(kwh, abs=0.0016) and g.settle("p", w, 3620.0) == [], (back_s, w, got)
    g = SteadyGaps()
    g.hold("p", 120.0, 0.0, "d", 1, 0.2)
    g.hold("p", 120.0, 10.0, "d", 1, 0.2)
    assert g.settle("p", None, 311.0) == [] and g.settle("p", 120.0, 20.0) == [], "gone for longer: dropped at once"


def test_the_energy_held_back_outlives_a_restart():
    """#1309: saved, and counted if the plug reads about the same within minutes; its old reading may also still stand."""
    import json

    from core.sockets import SteadyGaps

    def saved():
        g = SteadyGaps()
        for i in range(361):
            g.hold("p", 120.0, i * 10.0, "2027-01-01", 1, 0.2 if i < 100 else None)
        return json.loads(json.dumps(g.dump()))
    for wait, w, kwh in ((120.0, 118.0, 0.124), (301.0, 118.0, 0.0), (120.0, 0.0, 0.0)):
        g = SteadyGaps(saved())
        assert w == 0.0 or wait > 300 or g.settle("p", None, 3600.0 + wait / 2) == []              # (not back itself yet)
        parts = g.settle("p", w, 3600.0 + wait)
        assert sum(p[2] for p in parts) == pytest.approx(kwh, abs=1e-6), (wait, w)
        assert [p[3] for p in parts] == ([0.2, None] if kwh else [])
    g = SteadyGaps(saved())                                              # HomePower alone was reloaded: the same old reading
    g.hold("p", 120.0, 3660.0, "2027-01-01", 1, None)
    assert sum(p[2] for p in g.settle("p", 0.0)) == pytest.approx(0.122)  # then switched off: it was on all along
    part = ["2027-01-01", 1, 0.5, None]
    for bad in (None, 5, {"p": 5}, {"p": {"parts": 5}}, {"p": {"parts": [part, 5]}}, {"p": {"parts": [part[:3]]}},
                {"p": {"parts": [["x", *part[1:]]]}}, {"p": {"parts": [[part[0], 48, 0.5, None]]}},
                {"p": {"w": 1e308, "parts": [part]}}, {"p": {"parts": [[part[0], 1, 1e308, None]]}}, {"p": {"parts": [[part[0], 1, 0.5, -1e308]]}}):
        assert SteadyGaps(bad).dump() == {}, bad
    odd = SteadyGaps({"p": {"w": "x", "last": None, "parts": [[part[0], 1, -5, "x"]]}}).dump()
    assert odd == {"p": {"w": 0.0, "since": 0.0, "last": 0.0, "parts": [[part[0], 1, 0.0, 0.0]]}}


def test_the_held_energy_reaches_the_sockets_totals():
    from datetime import datetime

    from hp.coord_sockets import CoordSocketsMixin
    from hp.core.advice import HouseNights
    from hp.core.energy import EnergyMeter

    class C(CoordSocketsMixin):
        def __init__(self):
            self.meter, self.nights = EnergyMeter(), HouseNights()
            self._init_sockets(None)
    c, t = C(), datetime(2026, 12, 25, 14, 10)
    c.set_sockets([sock("printer"), sock("lamp")])

    def cycle(wall, w, stale=False):
        c.socket_readings = {"printer": {"w": w, "stale": stale}}
        c._account_sockets(t, wall, 0.2)
    cycle(0, 110.0)
    cycle(10, 110.0)
    for i in range(2, 362):
        cycle(i * 10, 110.0, stale=True)
    before = c.meter.get("sock:printer_in")
    cycle(3620, 108.0)
    cycle(3630, 108.0)
    assert before == pytest.approx(110 * 10 / 3.6e6) and c.meter.get("sock:printer_in") == pytest.approx(0.1109, abs=0.0001)      # (not a step short at either end)
    was = c.meter.get("sock:printer_in")
    cycle(3633, None), cycle(3636, None)                       # unavailable for a moment (#1022): bridged
    cycle(3640, 108.0)
    assert c.meter.get("sock:printer_in") - was == pytest.approx(108 * 10 / 3.6e6)
    day = c.socket_log.day("2026-12-25", "printer")
    assert day["kwh"][28] == pytest.approx(c.meter.get("sock:printer_in")) and day["cost"] == pytest.approx(day["kwh"][28] * 0.2)
    cycle(3650, 108.0, stale=True)
    c.set_sockets([sock("lamp")])
    assert not c._socket_gaps._gaps, "a socket taken away leaves nothing behind"


def test_a_save_of_the_sockets_energy_keeps_the_finished_days_and_misses_no_change():
    import random
    from core.sockets import SocketLog
    r, log = random.Random(4), SocketLog()

    def fresh():
        return {d: {s: {"kwh": [round(x, 5) for x in v["kwh"]], "cost": round(v["cost"], 4), "priced": round(v["priced"], 5)}
                    for s, v in socks.items()} for d, socks in log.days.items()}
    for n in range(600):
        log.add(f"2026-11-{1 + n // 40 + r.randint(0, 1):02d}", r.randrange(48), r.choice("abc"), r.random() / 7, r.choice([None, 0.3]))
        if n % 97 == 0:
            log.move("c", "d")
        if n % 211 == 0:
            log.forget("b")
        if n % 5 == 0:
            assert log.dump() == fresh()
    last = max(log.days)
    was = log.dump()
    log.add(last, 3, "a", 1.0, None)
    now = log.dump()
    assert now[last] is not was[last] and all(now[d] is was[d] for d in was if d != last)
