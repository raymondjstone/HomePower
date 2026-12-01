"""Sockets (core/sockets.py): checking what is stored, reading a socket's figure, the Flow chart's branches and the day log."""
import pytest

from core.serde import ValidationError
from core.sockets import STALE_S, SocketLog, branch_key, branches, clash, socket_from_dict, socket_watts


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
