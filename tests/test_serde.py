import pytest

from core.models import Mode
from core.serde import (ValidationError, device_from_dict, device_to_dict,
                        schedule_from_dict, schedule_to_dict)

DEV = {
    "device_id": "x1", "name": "X1", "kind": "custom", "capacity_wh": 5000,
    "max_charge_w": 3000, "max_discharge_w": 3000, "min_soc": 10,
    "entities": {"soc": "sensor.a", "power": "sensor.b", "mode": "select.c", "set_power": "number.d"},
    "mode_map": {"auto": "A", "charge": "C", "discharge": "D", "hold": "H"},
}
SCH = {"id": "s1", "device_ids": ["x1"], "start": "23:30", "end": "07:30", "mode": "charge",
       "power_w": 3000, "target_soc": 100, "days": [0, 1, 2], "season_start": "10-01", "season_end": "03-31"}


def test_device_roundtrip():
    c = device_from_dict(DEV)
    assert device_from_dict(device_to_dict(c)) == c


def test_device_requires_entities_and_modes():
    with pytest.raises(ValidationError):
        device_from_dict({**DEV, "entities": {"soc": "sensor.a"}})
    with pytest.raises(ValidationError):
        device_from_dict({**DEV, "mode_map": {"auto": "A"}})


def test_schedule_roundtrip():
    e = schedule_from_dict(SCH)
    assert e.desired.mode is Mode.CHARGE and e.season_start == (10, 1)
    assert schedule_from_dict(schedule_to_dict(e)) == e


def test_schedule_validation():
    with pytest.raises(ValidationError):
        schedule_from_dict({**SCH, "start": "07:00", "end": "07:00"})
    with pytest.raises(ValidationError):
        schedule_from_dict({**SCH, "days": []})
    for days in ([float("inf")], [float("nan")], ["x"], 5):          # Infinity: a restored backup file can hold it (json.loads)
        with pytest.raises(ValidationError):
            schedule_from_dict({**SCH, "days": days})
    with pytest.raises(ValidationError):
        schedule_from_dict({**SCH, "season_end": None})
    for bad in ("13-01", "02-30", "00-10", "06-31"):                # not a day of the year: refused, not a season that never matches
        with pytest.raises(ValidationError):
            schedule_from_dict({**SCH, "season_end": bad})
    assert schedule_from_dict({**SCH, "season_end": "02-29"}).season_end == (2, 29)


def test_all_day_needs_condition():
    with pytest.raises(ValidationError):
        schedule_from_dict({**SCH, "all_day": True})
    e = schedule_from_dict({**SCH, "all_day": True, "condition_entity": "binary_sensor.cheap_rate"})
    assert schedule_from_dict(schedule_to_dict(e)) == e


ANKER = {"device_id": "x1", "name": "X1", "kind": "anker_x1", "capacity_wh": 5000, "max_charge_w": 3000,
         "max_discharge_w": 3000, "min_soc": 10, "connection": {"host": "192.168.1.50"}}
ECO = {"device_id": "e", "name": "E", "kind": "ecoflow_stream_ultra_x", "capacity_wh": 5000, "max_charge_w": 2300,
       "max_discharge_w": 2300, "connection": {"region": "eu", "access_key": "a", "secret_key": "s", "sn": "BK61"}}


def test_anker_direct_defaults_to_monitor_only_and_roundtrips():
    c = device_from_dict(ANKER)
    assert c.extra["connection"] == {"host": "192.168.1.50", "port": 502, "unit_id": 1}
    assert c.extra["control_enabled"] is False and c.extra["watchdog"] is True and "restore_mode" not in c.extra
    assert Mode.CHARGE in c.caps.supported_modes
    assert device_from_dict(device_to_dict(c)) == c
    assert device_from_dict({**ANKER, "control_enabled": True}).extra["control_enabled"] is True


def test_direct_connection_validation():
    with pytest.raises(ValidationError):
        device_from_dict({**ANKER, "connection": {}})
    with pytest.raises(ValidationError):
        device_from_dict({**ECO, "connection": {"region": "eu", "access_key": "a"}})
    with pytest.raises(ValidationError):
        device_from_dict({**ECO, "connection": {**ECO["connection"], "region": "mars"}})


def test_ecoflow_offers_auto_hold_and_charge_but_no_power_control():
    c = device_from_dict(ECO).caps
    assert c.supported_modes == {Mode.AUTO, Mode.HOLD, Mode.CHARGE} and not c.power_control


def test_fill_from_probe_uses_battery_values_and_keeps_user_overrides():
    from core.serde import fill_from_probe
    info = {"capacity_wh": 10000, "max_charge_w": 3600, "max_discharge_w": 3600, "min_soc": 10}
    out = fill_from_probe({"name": "x", "capacity_wh": "", "max_charge_w": None}, info)
    assert out["capacity_wh"] == 10000 and out["max_charge_w"] == 3600 and out["min_soc"] == 10
    assert fill_from_probe({"capacity_wh": 8000}, info)["capacity_wh"] == 8000   # user override wins
    assert fill_from_probe({}, {"capacity_wh": None}).get("capacity_wh") is None  # nothing invented


def test_panel_devices_use_current_modes_not_the_saved_copy():
    from core.serde import current_abilities
    old = {**device_to_dict(device_from_dict(ECO)), "supported_modes": ["auto", "hold"], "max_charge_w": 0, "power_control": True}
    out = current_abilities(old)
    assert "charge" in out["supported_modes"] and out["power_control"] is False and out["max_charge_w"] > 0
    assert current_abilities({"device_id": "x", "kind": "ecoflow_stream_ultra_x", "connection": {}}) == {}   # unreadable: left as saved


def test_on_off_words_are_read_as_words():
    from hp.core.serde import device_from_dict
    e = schedule_from_dict({**SCH, "enabled": "false"})
    assert e.enabled is False
    assert schedule_from_dict({**SCH, "enabled": "on"}).enabled is True
    with pytest.raises(ValidationError):
        schedule_from_dict({**SCH, "enabled": "maybe"})
    d = device_from_dict({"device_id": "x", "kind": "anker_solarbank_max_ac", "capacity_wh": 5000, "max_charge_w": 1000,
                          "max_discharge_w": 1000, "connection": {"host": "1.2.3.4"}, "control_enabled": "false"})
    assert d.extra["control_enabled"] is False                 # a monitor-only battery stays monitor-only


def test_kilowatts_typed_for_watts_are_refused_as_they_are_saved():
    # #1015
    import pytest
    from core.serde import WATT_FIELDS, ValidationError, check_watts
    for key in WATT_FIELDS:
        for typed, enter in ((2.4, "2400"), ("3.68", "3680"), (15, "15000"), (30, "30000")):
            with pytest.raises(ValidationError, match=f"in watts: .* enter {enter}$"):
                check_watts({key: typed})
        check_watts({key: 5}, {key: 5})                              # saved before: left alone
        for fine in (0, None, "", 100, 2400, -5, "x", 10 ** 400):
            check_watts({key: fine})
    check_watts({})


def test_stream_batteries_are_planned_at_what_they_charge_at():
    # #1127: 2300 W is what an Ultra X's sockets pass on; it charges at 1200 W (EcoFlow's specification, and 60 days of one's readings)
    from core.profiles import PROFILE_BY_ID, right_charge_w

    assert {k: PROFILE_BY_ID[f"ecoflow_stream_{k}"]["default_charge_w"] for k in ("ac", "pro", "ultra", "ultra_x", "max", "ac_5000")} == \
        {"ac": 800, "pro": 1050, "ultra": 1050, "ultra_x": 1200, "max": 1050, "ac_5000": 3000}
    old = {"kind": "ecoflow_stream_ultra", "max_charge_w": 2300, "name": "U"}
    assert right_charge_w(old) == {**old, "max_charge_w": 1050} and old["max_charge_w"] == 2300
    for kept in ({**old, "max_charge_w": 900}, {**old, "kind": "ecoflow_stream_ac_5000"}, {"max_charge_w": 2300}, {**old, "kind": []}):
        assert right_charge_w(kept) is kept


def test_a_blank_minimum_is_a_safe_one():
    # #1133: the form sends an empty box as "", which was saved as 0 %
    from core.serde import with_safe_floor

    for blank in ({**DEV, "min_soc": ""}, {**DEV, "min_soc": None}, {k: v for k, v in DEV.items() if k != "min_soc"}):
        assert device_from_dict(with_safe_floor(blank)).caps.min_soc == 10
    typed = {**DEV, "min_soc": 0}
    assert with_safe_floor(typed) is typed


@pytest.mark.parametrize("key", ["start", "end"])
def test_a_schedule_with_a_time_cleared_is_refused(key):
    # #1134: it ran from midnight, or until midnight, without a word
    for blank in ("", None):
        with pytest.raises(ValidationError, match=f"the {key} time is missing"):
            schedule_from_dict({**SCH, key: blank})
        assert schedule_from_dict({**SCH, key: blank, "all_day": True, "condition_entity": "binary_sensor.x"}).all_day
