from core.models import Desired, Mode
from core.serde import ValidationError, device_from_dict
from core.strategies import interpret, plan
import pytest

BASE = {"name": "B", "capacity_wh": 5000, "max_charge_w": 3000, "max_discharge_w": 2500, "min_soc": 10}


def generic():
    return device_from_dict({**BASE, "device_id": "g", "kind": "custom",
        "entities": {"soc": "sensor.a", "power": "sensor.b", "mode": "select.c", "set_power": "number.d"},
        "mode_map": {"auto": "A", "charge": "C", "discharge": "D", "hold": "H"}})


def test_generic_plan_orders_limits_before_mode():
    c = generic()
    p = plan(c.extra, c.caps, Desired(Mode.CHARGE, 1000))
    assert [x[0] for x in p] == ["number", "select"] and p[-1][2]["option"] == "C"


def test_generic_read_back_and_sign():
    c = generic()
    a = interpret(c.extra, c.caps, {"soc": "50", "power": "800", "mode": "D", "set_power": "800"})
    assert (a.mode, a.set_power_w, a.power_w, a.online) == (Mode.DISCHARGE, 800, 800.0, True)
    assert interpret(c.extra, c.caps, {"mode": "unavailable"}).online is False


def test_generic_requires_entities_and_modes():
    with pytest.raises(ValidationError):
        device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": {"soc": "sensor.a"}, "mode_map": {}})
    with pytest.raises(ValidationError):
        device_from_dict({**BASE, "device_id": "g", "kind": "custom",
                          "entities": {"soc": "sensor.a", "power": "sensor.b", "mode": "select.c", "set_power": "number.d"},
                          "mode_map": {"auto": "A"}})


def test_generic_plan_clamps_power_to_the_battery_limit():
    c = generic()                                           # max charge 3000 / discharge 2500
    assert plan(c.extra, c.caps, Desired(Mode.CHARGE, 99999))[0][2]["value"] == 3000
    assert plan(c.extra, c.caps, Desired(Mode.DISCHARGE, 99999))[0][2]["value"] == 2500


def test_an_option_shared_by_two_modes_reads_back_as_unknown_not_as_the_wrong_one():
    from core.reconcile import diff
    c = device_from_dict({**BASE, "device_id": "g", "kind": "custom",
        "entities": {"soc": "sensor.a", "power": "sensor.b", "mode": "select.c", "set_power": "number.d"},
        "mode_map": {"auto": "Self", "charge": "C", "discharge": "D", "hold": "Self"}})
    a = interpret(c.extra, c.caps, {"soc": "50", "power": "0", "mode": "Self"})
    assert a.mode is None                                       # could be Auto or Hold
    assert not diff(Desired(Mode.AUTO), a)                      # handing back is not re-sent every cycle
    assert interpret(c.extra, c.caps, {"soc": "50", "power": "0", "mode": "C"}).mode is Mode.CHARGE


SOLIS = {"soc": "sensor.a", "power": "sensor.b", "mode": "select.c", "set_power": "number.chg", "set_power_discharge": "number.dis"}


def test_a_shared_option_is_not_taken_for_every_mode():
    """#562: a Charge that ended by itself read as unknown, which counted as 'as wanted', and was never sent again."""
    from core.reconcile import Decision, decide, diff
    c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": SOLIS,
                          "mode_map": {"auto": "None", "charge": "C", "discharge": "D", "hold": "None"}})
    a = interpret(c.extra, c.caps, {"soc": "50", "power": "0", "mode": "None", "set_power": "1000"})
    assert a.mode is None and a.maybe == (Mode.AUTO, Mode.HOLD)
    assert a.could_be(Mode.AUTO) and a.could_be(Mode.HOLD) and not a.could_be(Mode.CHARGE)
    assert decide(Desired(Mode.CHARGE, 1000), a, now=0, last_apply=None)[0] is Decision.APPLY
    assert diff(Desired(Mode.CHARGE, 1000), a)[0].actual == "auto / hold"
    a = interpret(c.extra, c.caps, {"soc": "50", "power": "0", "mode": "Something else"})
    assert a.mode is None and not a.maybe and a.could_be(Mode.CHARGE)       # an option not in the map: not known at all


def test_a_discharge_set_point_of_its_own():
    c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": SOLIS,
                          "mode_map": {"auto": "None", "charge": "C", "discharge": "D"}})
    assert plan(c.extra, c.caps, Desired(Mode.DISCHARGE, 900))[0][2] == {"entity_id": "number.dis", "value": 900}
    assert plan(c.extra, c.caps, Desired(Mode.CHARGE, 800))[0][2] == {"entity_id": "number.chg", "value": 800}
    st = {"soc": "50", "power": "0", "set_power": "800", "set_power_discharge": "900"}
    assert interpret(c.extra, c.caps, {**st, "mode": "D"}).set_power_w == 900
    assert interpret(c.extra, c.caps, {**st, "mode": "C"}).set_power_w == 800


def test_a_discharge_set_point_of_its_own_where_auto_is_the_same_option():
    """#1332: the charge power was read back, and the same discharge sent for ever."""
    from core.reconcile import diff
    for hold in ("H", "S"):
        c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": SOLIS,
                              "mode_map": {"auto": "S", "charge": "C", "discharge": "S", "hold": hold}})
        a = interpret(c.extra, c.caps, {"soc": "50", "power": "0", "mode": "S", "set_power": "2500", "set_power_discharge": "900"})
        assert a.set_power_w == 900 and not diff(Desired(Mode.DISCHARGE, 900), a), hold
    # one option for everything, its discharge power not read now: the charge power is what there is
    c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": SOLIS,
                          "mode_map": {"auto": "S", "charge": "S", "discharge": "S", "hold": "S"}})
    assert interpret(c.extra, c.caps, {"soc": "50", "power": "0", "mode": "S", "set_power": "700"}).set_power_w == 700


def test_a_battery_with_no_hold():
    c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": SOLIS,
                          "mode_map": {"auto": "None", "charge": "C", "discharge": "D", "hold": ""}})
    assert c.caps.supported_modes == {Mode.AUTO, Mode.CHARGE, Mode.DISCHARGE}
    with pytest.raises(ValueError):
        plan(c.extra, c.caps, Desired(Mode.HOLD))


def ecoflow_cloud(kind="ecoflow_cloud_delta_pro_3", **ents):
    return device_from_dict({**BASE, "device_id": "e", "kind": kind, "entities": {"soc": "sensor.lvl", **ents}})


def test_ecoflow_cloud_is_monitor_only_and_reads_each_kind_of_power():
    """#659-#662: EcoFlow devices through EcoFlow-Cloud. Auto only, nothing sent; the battery power is its own figure, else
    the storage output turned round, else total in less total out; the solar inputs added."""
    c = ecoflow_cloud(power="sensor.bp", storage_out="sensor.so", total_in="sensor.i", total_out="sensor.o",
                      solar="sensor.pv", solar2="sensor.pv2")
    assert c.extra["strategy"] == "ecoflow_cloud" and c.caps.supported_modes == frozenset({Mode.AUTO}) and not c.caps.power_control
    assert plan(c.extra, c.caps, Desired(Mode.AUTO)) == []
    with pytest.raises(ValueError):
        plan(c.extra, c.caps, Desired(Mode.CHARGE, 1000))
    st = {"soc": "64", "power": "-300", "storage_out": "500", "total_in": "900", "total_out": "200", "solar": "120", "solar2": "30"}
    a = interpret(c.extra, c.caps, st)
    assert (a.online, a.soc, a.power_w, a.mode, a.pv_w) == (True, 64.0, -300.0, Mode.AUTO, 150.0)
    a = interpret(c.extra, c.caps, {**st, "power": "unavailable"})
    assert (a.power_w, a.pv_w) == (-500.0, 150.0)                                     # the storage output, + discharging
    a = interpret(c.extra, c.caps, {**st, "power": None, "storage_out": "unknown", "solar": "x", "solar2": None})
    assert (a.power_w, a.pv_w) == (700.0, None)                                       # in less out; no solar read
    a = interpret(c.extra, c.caps, {"soc": "50", "total_in": "900", "total_out": "unknown"})
    assert a.power_w is None                                                          # half a pair is no figure
    assert interpret(c.extra, c.caps, {"soc": "unavailable", "power": "10"}).online is False


def test_ecoflow_cloud_needs_only_the_level():
    for kind in ("ecoflow_cloud_delta_pro_3", "ecoflow_cloud_delta", "ecoflow_cloud_river", "ecoflow_cloud_ocean_pro",
                 "ecoflow_cloud_smart_home_panel"):
        assert ecoflow_cloud(kind).extra["driver"] == "ecoflow_cloud_entities"
    with pytest.raises(ValidationError):
        device_from_dict({**BASE, "device_id": "e", "kind": "ecoflow_cloud_river", "entities": {"power": "sensor.p"}})


def test_ecoflow_cloud_auto_fill_finds_its_entities_by_name():
    """The auto-fill patterns pick EcoFlow-Cloud's own entity names (const.py), each its own field."""
    import re

    from core.profiles import DRIVERS

    rx = {f["k"]: re.compile(f["rx"], re.I) for f in DRIVERS["ecoflow_cloud_entities"]["entities"]}
    names = {"soc": ["Battery Level", "Combined Battery Level", "sensor.river_3_plus_battery_level RIVER 3 Plus Battery Level"],
             "power": ["Battery Power"], "storage_out": ["Storage Output Power"], "total_in": ["Total In Power"],
             "total_out": ["Total Out Power"],
             "solar": ["Total Solar", "Solar In Power", "Solar High Voltage Input Power", "Solar (1) In Power",
                       "sensor.delta_2_max_solar_1_in_power DELTA 2 Max Solar (1) In Power"],
             "solar2": ["Solar Low Voltage Input Power", "Solar (2) In Power", "Solar Input Power (MPPT 2)",
                        "sensor.delta_3_plus_solar_input_power_mppt_2 DELTA 3 Plus Solar Input Power (MPPT 2)"]}
    for k, ns in names.items():
        for n in ns:
            assert rx[k].search(n), (k, n)
    assert not rx["total_in"].search("Total Out Power") and not rx["solar2"].search("Solar High Voltage Input Power")
    # the whole unit's level only, never one pack's (EcoFlow-Cloud 1.9 gives a RIVER 3's extra battery its own sensors): picked
    # first by the auto-fill, an extra battery's level would read as the unit's
    for n in ("Main Battery Level", "Slave 1 Battery Level", "Slave Battery Level", "Battery level SOC", "Battery Level (Precise)",
              "sensor.river_3_plus_slave_1_battery_level RIVER 3 Plus Slave 1 Battery Level",
              "sensor.delta_pro_3_main_battery_level DELTA Pro 3 Main Battery Level",
              "sensor.delta_2_max_battery_level_soc DELTA 2 Max Battery level SOC", "Max Charge Level"):
        assert not rx["soc"].search(n), n
    assert rx["soc"].search("sensor.x_battery_level Socket room Battery Level")      # "Soc..." in a name is not the SOC copy
    for n in ("Solar (2) In Power", "Solar Input Power (MPPT 2)", "Solar In Current"):
        assert not rx["solar"].search(n), n


def test_hold_on_the_option_of_discharge_or_charge_is_at_0_w():
    """#1215: only the option was sent, and the battery went on at the power set last."""
    ents = {"soc": "sensor.a", "power": "sensor.b", "mode": "select.c", "set_power": "number.d", "set_power_discharge": "number.e"}
    for same, extra_ent, number in (("discharge", True, "number.e"), ("discharge", False, "number.d"), ("charge", True, "number.d")):
        own = dict(ents) if extra_ent else {k: v for k, v in ents.items() if k != "set_power_discharge"}
        mm = {"auto": "A", "charge": "C", "discharge": "D"}
        c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": own, "mode_map": {**mm, "hold": mm[same]}})
        cmds = plan(c.extra, c.caps, Desired(Mode.HOLD))
        assert [(x[2]["entity_id"], x[2].get("value", x[2].get("option"))) for x in cmds] == [(number, 0), ("select.c", mm[same])]
        key = "set_power_discharge" if number == "number.e" else "set_power"
        st = {"soc": "50", "power": "0", "mode": mm[same], "set_power": "700", "set_power_discharge": "700"}
        assert interpret(c.extra, c.caps, {**st, key: "0"}).mode is Mode.HOLD
        a = interpret(c.extra, c.caps, st)
        assert a.mode is Mode(same) and a.set_power_w == 700


def test_charge_and_discharge_on_one_option():
    """#1217: only the wanted way's power was set, and the other one stayed on."""
    from dataclasses import replace

    from core.reconcile import diff
    ents = {"soc": "sensor.a", "power": "sensor.b", "mode": "select.c", "set_power": "number.d", "set_power_discharge": "number.e"}
    key = {v: k for k, v in ents.items()}
    orders = [Desired(Mode.CHARGE, 1000), Desired(Mode.DISCHARGE, 400), Desired(Mode.HOLD), Desired(Mode.CHARGE, 300), Desired(Mode.AUTO),
              Desired(Mode.DISCHARGE, 900), Desired(Mode.AUTO)]
    for mm in ({"auto": "A", "hold": "H"}, {"auto": "A", "hold": "M"}, {"auto": "M", "hold": "H"}, {"auto": "M", "hold": "M"}):
        c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": ents, "mode_map": {**mm, "charge": "M", "discharge": "M"}})
        assert Mode.DISCHARGE in c.caps.supported_modes
        st = {"soc": "50", "power": "0", "mode": "A", "set_power": "500", "set_power_discharge": "700"}
        for want in orders:
            cmds = plan(c.extra, c.caps, want)
            if want.mode in (Mode.CHARGE, Mode.DISCHARGE):
                assert [x[2].get("value") for x in cmds] == [0, want.power_w, None]          # the other way's off first, the mode last
            for _, _, data in cmds:
                st[key[data["entity_id"]]] = str(data.get("value", data.get("option")))
            net = float(st["set_power"]) - float(st["set_power_discharge"]) if st["mode"] == "M" else 0
            assert net == {Mode.CHARGE: want.power_w, Mode.DISCHARGE: -(want.power_w or 0)}.get(want.mode, 0), (mm, want)
            assert diff(want, interpret(c.extra, c.caps, st)) == [], (mm, want)
        both = interpret(c.extra, c.caps, {**st, "mode": "M", "set_power": "1000", "set_power_discharge": "600"})
        assert both.mode is Mode.CHARGE and both.set_power_w == 400 and diff(orders[0], both)
        rest = interpret(c.extra, c.caps, {**st, "mode": "M", "set_power": "0", "set_power_discharge": "0"})       # neither way
        own = [Mode(k) for k, v in mm.items() if v == "M"]
        assert (rest.mode, list(rest.maybe)) == ((own[0], []) if len(own) == 1 else (None, own or [Mode.CHARGE, Mode.DISCHARGE])), mm
        assert plan(c.extra, c.caps, replace(orders[1], power_w=None))[1][2]["value"] == c.caps.max_discharge_w
    # one power entity: nothing would say which way, so it is never told to discharge
    one = {k: v for k, v in ents.items() if k != "set_power_discharge"}
    c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": one, "mode_map": {"auto": "A", "hold": "H", "charge": "M", "discharge": "M"}})
    assert Mode.DISCHARGE not in c.caps.supported_modes and Mode.CHARGE in c.caps.supported_modes
    st = {"soc": "50", "power": "0", "mode": "M", "set_power": "700"}
    assert interpret(c.extra, c.caps, st).mode is Mode.CHARGE
    c = device_from_dict({**BASE, "device_id": "g", "kind": "custom", "entities": one, "mode_map": {"auto": "A", "hold": "M", "charge": "M", "discharge": "M"}})
    assert interpret(c.extra, c.caps, st).mode is Mode.CHARGE and interpret(c.extra, c.caps, {**st, "set_power": "0"}).mode is Mode.HOLD
    assert [x[2].get("value") for x in plan(c.extra, c.caps, Desired(Mode.HOLD))] == [0, None]
