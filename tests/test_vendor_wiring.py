"""The catalogue entries and setup validation for the batteries of #450-#468: connection fields checked by their type, the
profile's own defaults, and the entity-form batteries with a strategy of their own."""
import pytest

from core.models import Mode
from core.profiles import DRIVERS, PROFILE_BY_ID, PROFILES
from core.serde import ValidationError, _fields, device_from_dict

BASE = {"capacity_wh": 5000, "max_charge_w": 2000, "max_discharge_w": 2000}


def dev(kind, conn=None, **kw):
    return device_from_dict({"device_id": "b", "name": "B", "kind": kind, **BASE, "connection": conn or {}, **kw})


def test_every_new_driver_is_in_the_catalogue():
    for kind in ("alphaess", "huawei_luna2000", "marstek_venus", "solis_hybrid", "zonneplan_nexus", "sungrow_sh", "solax_hybrid",
                 "foxess_h1", "foxess_h3", "victron_gx_ess", "sunsynk_hybrid", "solaredge_storedge", "sigenergy", "zendure_solarflow", "sessy",
                 "indevolt", "homewizard_plugin_battery", "hoymiles_ms_a2", "hoymiles_hibattery", "tesla_powerwall",
                 "anker_solarbank_cloud", "goodwe", "zendure_ha"):
        p = PROFILE_BY_ID[kind]
        spec = DRIVERS[p["driver"]]
        assert spec.get("form") in ("fields", "entities") and spec["setup_help"], kind
    assert len({p["id"] for p in PROFILES}) == len(PROFILES)


def test_fields_are_checked_by_type():
    c = dev("marstek_venus", {"host": " 10.0.0.3 ", "model": "e_v3", "serial": "S1"}).extra["connection"]
    assert c == {"host": "10.0.0.3", "port": 502, "unit_id": 1, "model": "e_v3", "serial": "S1"}
    assert dev("foxess_h3", {"host": "fox.local"}).extra["connection"]["model"] == "h3"           # the profile's own default
    assert dev("alphaess", {"host": "10.0.0.1"}).extra["connection"]["unit_id"] == 85
    assert dev("solaredge_storedge", {"host": "fe80::1"}).extra["connection"]["port"] == 1502
    assert dev("victron_gx_ess", {"host": "h", "vebus_unit": "228", "phases": "3"}).extra["connection"]["vebus_unit"] == 228
    s = dev("sessy", {"host": "h", "username": "abc", "password": " p w "}).extra["connection"]
    assert s["password"] == " p w "                                       # a password is kept exactly as typed
    assert "battery_host" not in dev("homewizard_plugin_battery", {"host": "h"}).extra["connection"]
    with pytest.raises(ValidationError, match="IP address is required"):
        dev("alphaess", {})
    with pytest.raises(ValidationError, match="host name"):
        dev("alphaess", {"host": "10.0.0.1/evil"})
    with pytest.raises(ValidationError, match="too long"):
        dev("alphaess", {"host": "a" * 254})
    with pytest.raises(ValidationError, match="Model must be one of"):
        dev("marstek_venus", {"host": "h", "model": "z"})
    with pytest.raises(ValidationError, match="Port"):
        dev("alphaess", {"host": "h", "port": 70000})
    with pytest.raises(ValidationError, match="only letters"):
        dev("hoymiles_ms_a2", {"device_id": "a/#"})
    with pytest.raises(ValidationError, match="Password"):
        dev("sessy", {"host": "h", "username": "abc"})
    flags = _fields([{"k": "flag", "label": "Flag", "type": "bool", "default": True}], {}, {})
    assert flags == {"flag": True}


def test_modes_and_power_control_per_battery():
    assert dev("solis_hybrid", {"host": "h"}).caps.supported_modes == frozenset({Mode.AUTO, Mode.CHARGE, Mode.DISCHARGE})
    hw = dev("homewizard_plugin_battery", {"host": "h"})
    assert hw.caps.supported_modes == frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}) and hw.caps.power_control is False
    assert dev("sunsynk_hybrid", {"host": "h"}).caps.supported_modes == frozenset(Mode)


def test_entity_form_batteries():
    pw = dev("tesla_powerwall", entities={"soc": "sensor.c", "power": "sensor.p", "reserve": "number.r", "junk": "x"})
    assert pw.extra["driver"] == "tesla_powerwall" and pw.extra["entities"] == {"soc": "sensor.c", "power": "sensor.p", "reserve": "number.r"}
    assert pw.extra["strategy"] == "generic" and pw.extra["mode_map"] == {} and "connection" not in pw.extra
    with pytest.raises(ValidationError, match="Backup reserve"):
        dev("tesla_powerwall", entities={"soc": "sensor.c", "power": "sensor.p"})
    zh = dev("zendure_ha", entities={"soc": "sensor.s", "charge": "sensor.c", "discharge": "sensor.d", "ac_mode": "select.m",
                                     "input_limit": "number.i", "output_limit": "number.o"})
    assert zh.extra["driver"] == "zendure_ha" and zh.extra["mode_map"] == {} and zh.caps.supported_modes == frozenset(Mode)
    with pytest.raises(ValidationError, match="Output limit"):
        dev("zendure_ha", entities={"soc": "sensor.s", "charge": "sensor.c", "discharge": "sensor.d", "ac_mode": "select.m",
                                    "input_limit": "number.i"})
    ak = dev("anker_solarbank_cloud", entities={"soc": "sensor.s", "power": "sensor.p", "mode": "select.u", "set_power": "number.o"},
             mode_map={"auto": "smartmeter", "discharge": "manual", "hold": "manual"})
    assert ak.extra["strategy"] == "anker_solix" and ak.caps.supported_modes == frozenset({Mode.AUTO, Mode.DISCHARGE, Mode.HOLD})
    with pytest.raises(ValidationError, match="Hold"):
        dev("anker_solarbank_cloud", entities={"soc": "sensor.s", "power": "sensor.p", "mode": "select.u", "set_power": "number.o"},
            mode_map={"auto": "smartmeter", "discharge": "manual"})


def test_every_entity_field_has_a_label_in_the_configure_flow():
    """The Configure > Add battery form names each entity field from strings.json (e_<key>): one missing shows a bare key."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "custom_components" / "homepower"
    for name in ("strings.json", "translations/en.json"):
        labels = json.loads((root / name).read_text(encoding="utf-8"))["options"]["step"]["entity_details"]["data"]
        keys = {f["k"] for spec in DRIVERS.values() if spec.get("form") == "entities" or spec is DRIVERS["entities"]
                for f in spec.get("entities", [])}
        assert not [k for k in keys if f"e_{k}" not in labels], name


def test_zendure_ha_entities_are_told_apart_by_name():
    """#501: the auto-fill patterns pick Zendure-HA's own entities by id or name, and not their neighbours."""
    import re
    spec = {f["k"]: re.compile(f["rx"], re.I) for f in DRIVERS["zendure_ha"]["entities"]}
    assert spec["soc"].search("sensor.hyper_electric_level") and spec["soc"].search("Hyper Battery (SoC)")
    assert not spec["soc"].search("sensor.hyper_soc_status Hyper SOC Status")
    assert spec["charge"].search("Hyper Battery Charge Power") and not spec["charge"].search("Hyper Battery Discharge Power")
    assert spec["discharge"].search("sensor.hyper_pack_input_power") and spec["input_limit"].search("AC Input Limit")
    assert not spec["input_limit"].search("number.hyper_output_limit Output Limit")


def test_an_address_as_it_is_pasted():
    # #1014: the bare address is kept, a port in it is refused saying where it goes, and what cannot be an address is refused
    from hp.core.meters import meter_from_dict
    meter = lambda h, kind: meter_from_dict({"meter_id": "m", "name": "M", "kind": kind, "connection": {"host": h}})["connection"]["host"]
    ways = [lambda h, k=k: dev(k, {"host": h}).extra["connection"]["host"] for k in ("anker_e5000_pro", "alphaess", "zendure_solarflow")]
    ways += [lambda h, k=k: meter(h, k) for k in ("opendtu", "apsystems_ez1", "anker_smart_meter_gen2")]
    for way in ways:
        for typed, kept in ((" http://192.168.1.5/ ", "192.168.1.5"), ("https://Battery.local", "Battery.local"), ("modbus://10.0.0.5", "10.0.0.5"),
                            ("[fe80::1]", "fe80::1"), ("http://[fe80::1]/", "fe80::1"), ("fe80::1", "fe80::1"), ("10.0.0.5", "10.0.0.5")):
            assert way(typed) == kept, typed
        for typed in ("192.168.1.5:8080", "http://192.168.1.5:80/", "[fe80::1]:502", "battery.local:502"):
            with pytest.raises(ValidationError, match="given with a port"):
                way(typed)
        with pytest.raises(ValidationError, match="is required|must be an IP address"):
            way("http://")
        for typed in ("192.168.1..5", ".192.168.1.5", "battery..local", "b" * 64 + ".local"):        # (#1249)
            with pytest.raises(ValidationError, match="must be an IP address or a host name|should be an address or a host name"):
                way(typed)
        assert way("battery.local.") == "battery.local." and way("b" * 63 + ".local") == "b" * 63 + ".local"
    anker = ways[0]
    assert anker("my_battery") == "my_battery" and anker("küche.fritz.box") == "küche.fritz.box" and anker("fe80::1%eth0") == "fe80::1%eth0"
    for typed in ("my battery", "192,168,1,5", "me@10.0.0.1", "10.0.0.5/status", "x" * 254):
        with pytest.raises(ValidationError, match="must be an IP address or a host name"):
            anker(typed)


def test_what_is_copied_along_unseen_is_left_out():
    # #1123: a zero-width space or a direction mark pasted with an address; the joiners some alphabets and emoji need stay
    from core.address import tidy, without_unseen

    assert tidy("\u200bhttp://192.168.1.5/\u200e") == "192.168.1.5"
    farsi, family = "\u0646\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645", "\U0001f468\u200d\U0001f469"
    assert without_unseen({"id": 7, "d": {"key": "\ufeffAB\u00adC", "on": True, "l": ["\u2066x\u2069", None, farsi, family]}}) == \
        {"id": 7, "d": {"key": "ABC", "on": True, "l": ["x", None, farsi, family]}}
