"""Batteries found on the network, matched against the ones HomePower has (core/found.py)."""
from hp.core.found import anker_kinds, discovered_name, known_hosts, match_known, norm_serial
from hp.core.serde import device_from_dict, device_to_dict


def _anker(did="a", host="192.168.1.20", port=502, serial=None):
    conn = {"host": host, "port": port, **({"serial": serial} if serial else {})}
    return {"device_id": did, "name": did, "kind": "anker_e5000_pro", "driver": "anker_modbus", "connection": conn}


def _ecoflow_cloud(did="e", sn="ES21ABC123"):
    return {"device_id": did, "name": did, "kind": "ecoflow_stream_ultra", "driver": "ecoflow_stream", "connection": {"sn": sn, "region": "eu"}}


def test_new_battery_is_not_known():
    assert match_known({"a": _anker(serial="AAA")}, "anker", "192.168.1.30", 502, "BBB") == (None, None)
    assert match_known({}, "anker", "192.168.1.30", 502, None) == (None, None)


def test_same_battery_at_a_new_address_gets_the_new_address():
    did, update = match_known({"a": _anker(serial="AAA")}, "anker", "192.168.1.31", 502, "aaa ")
    assert did == "a" and update["connection"] == {"host": "192.168.1.31", "port": 502, "serial": "AAA"}


def test_same_battery_at_the_same_address_needs_nothing():
    assert match_known({"a": _anker(serial="AAA")}, "anker", "192.168.1.20", 502, "AAA") == ("a", None)


def test_a_battery_saved_without_its_serial_gets_it():
    did, update = match_known({"a": _anker()}, "anker", "192.168.1.20", 502, "AAA")
    assert did == "a" and update["connection"]["serial"] == "AAA" and update["connection"]["host"] == "192.168.1.20"


def test_another_battery_now_at_a_known_address_is_new():
    # the battery that had this address moved away, and a different one (another serial) got it
    assert match_known({"a": _anker(serial="AAA")}, "anker", "192.168.1.20", 502, "BBB") == (None, None)


def test_no_serial_matches_by_address_only():
    assert match_known({"a": _anker(serial="AAA")}, "anker", "192.168.1.20", 502, None) == ("a", None)
    assert match_known({"a": _anker(serial="AAA")}, "anker", "192.168.1.21", 502, None) == (None, None)


def test_vendors_do_not_match_each_other():
    assert match_known({"a": _anker(serial="AAA")}, "ecoflow", "192.168.1.20", 502, "AAA") == (None, None)


def test_an_ecoflow_battery_added_through_the_cloud_is_known_by_its_serial():
    # the same STREAM announcing itself on the network: no second copy is offered, and nothing is rewritten (it has no address)
    assert match_known({"e": _ecoflow_cloud()}, "ecoflow", "192.168.1.40", 502, "es21abc123") == ("e", None)


def test_known_hosts_are_the_local_batteries_only():
    assert known_hosts({"a": _anker(), "e": _ecoflow_cloud()}) == {"192.168.1.20"}


def test_the_serial_is_kept_through_validation():
    d = device_to_dict(device_from_dict({**_anker(serial="AAA"), "capacity_wh": 5000, "max_charge_w": 2000, "max_discharge_w": 2000}))
    assert d["connection"]["serial"] == "AAA"
    d = device_to_dict(device_from_dict({**_anker(), "capacity_wh": 5000, "max_charge_w": 2000, "max_discharge_w": 2000}))
    assert "serial" not in d["connection"]


def test_anker_model_choice_and_names():
    kinds, start = anker_kinds(True)
    assert start == "anker_x1" and {k["value"] for k in kinds} >= {"anker_x1", "anker_e5000_pro"}
    assert anker_kinds(False)[1] is None           # the Solarbank models cannot be told apart from the scan: the user picks
    # ...unless the product code in its serial says which (Anker's integration's product_info, v1.6.0)
    assert anker_kinds(False, "AZVDLSF1234567890")[1] == "anker_power_dock"
    assert anker_kinds(False, "azvdn7m1234567890")[1] == "anker_e5000_pro" and anker_kinds(False, "AZVE25H1234567890")[1] == "anker_solarbank_max_ac"
    assert anker_kinds(False, "AZVZZZZ1234567890")[1] is None and anker_kinds(True, "AZVDLSF1234567890")[1] == "anker_x1"
    assert "anker_power_dock" in {k["value"] for k in anker_kinds(False)[0]}
    assert discovered_name("ecoflow", "STREAM AC 5000", "ES21ABC123") == "STREAM AC 5000 C123"
    assert discovered_name("anker", None, None) == "Anker battery"
    assert norm_serial("  ") is None and norm_serial(" ab1 ") == "AB1"


def test_new_device_id_never_overwrites_and_is_always_valid():
    from hp.core.found import new_device_id
    assert new_device_id("Garage Battery", {}) == "garage_battery"
    assert new_device_id("Garage Battery", {"garage_battery": {}, "garage_battery_2": {}}) == "garage_battery_3"
    assert new_device_id("  ***  ", {}) == "battery"            # nothing usable in the name
    assert new_device_id(None, {"battery": {}}) == "battery_2"
    assert len(new_device_id("x" * 200, {})) <= 96               # the id limit save_device checks


def test_zendure_found_by_its_announced_name():
    """#500: a SolarFlow announces itself as Zendure-<model>-<MAC>; the MAC tells two apart and follows one that moves."""
    from hp.core.found import is_zendure_meter, zendure_announced
    assert zendure_announced("Zendure-SolarFlow800Pro-a1b2c3d4e5f6._zendure._tcp.local.") == ("SolarFlow800Pro", "A1B2C3D4E5F6")
    assert zendure_announced("Zendure-SolarFlow-2400-AC-A1B2C3D4E5F6") == ("SolarFlow-2400-AC", "A1B2C3D4E5F6")
    assert zendure_announced("Zendure-SolarFlow-800") == ("SolarFlow-800", None)          # no MAC: all of it is the model
    assert zendure_announced("Other-thing-A1B2C3D4E5F6") == (None, None) and zendure_announced("") == (None, None)
    assert zendure_announced("Zendure--A1B2C3D4E5F6") == (None, "A1B2C3D4E5F6")
    assert zendure_announced("Zendure-SmartMeter3CT") == ("SmartMeter3CT", None)          # one word: still its model (a meter)
    assert zendure_announced("Zendure-A1B2C3D4E5F6") == (None, "A1B2C3D4E5F6") and zendure_announced("Zendure") == (None, None)
    assert is_zendure_meter("SmartMeter3CT") and not is_zendure_meter("SolarFlow800") and not is_zendure_meter(None)
    assert discovered_name("zendure", None, "A1B2C3D4E5F6") == "Zendure SolarFlow E5F6"
    zen = {"device_id": "z", "name": "z", "kind": "zendure_solarflow", "connection": {"host": "192.168.1.40", "serial": "A1B2C3D4E5F6"}}
    did, update = match_known({"z": zen}, "zendure", "192.168.1.41", 80, "A1B2C3D4E5F6")
    assert did == "z" and update["connection"] == {"host": "192.168.1.41", "port": 80, "serial": "A1B2C3D4E5F6"}
    # saved without a port: the local API's own 80, not Modbus's 502
    assert match_known({"z": zen}, "zendure", "192.168.1.40", 80, "A1B2C3D4E5F6") == ("z", None)
    plain = {**zen, "connection": {"host": "192.168.1.40", "port": 80}}
    did, update = match_known({"z": plain}, "zendure", "192.168.1.40", 80, "A1B2C3D4E5F6")
    assert did == "z" and update["connection"]["serial"] == "A1B2C3D4E5F6"      # added by hand: learns its MAC
    assert match_known({"z": zen}, "anker", "192.168.1.40", 80, "A1B2C3D4E5F6") == (None, None)
    assert known_hosts({"z": zen}) == {"192.168.1.40"}          # the Anker scan leaves it alone too


# ---------------------------------------------------------------- the same battery or meter added twice (#1007)

def _bat(did, kind, conn=None, **kw):
    return {"device_id": did, "name": did.title(), "kind": kind, "connection": conn or {}, **kw}


def test_a_battery_already_here_is_recognised_under_another_name():
    from hp.core.found import same_battery

    here = {"sun": _bat("sun", "sunsynk_hybrid", {"host": "10.0.0.5", "port": 502, "unit_id": 1}, driver="sunsynk"),
            "eco": _bat("eco", "ecoflow_stream_5000", {"sn": "BK11ABC", "region": "eu"}, driver="ecoflow_stream"),
            "hoy": _bat("hoy", "hoymiles_ms", {"device_id": "MSA-280"}, driver="hoymiles"),
            "ent": _bat("ent", "custom", entities={"soc": "sensor.soc", "power": "sensor.p"})}
    at = lambda **kw: {"host": "10.0.0.5", "port": 502, "unit_id": 1, **kw}
    for new, name in (
            (_bat("x", "x", at(host=" 10.0.0.5 "), driver="sunsynk"), "Sun"),
            (_bat("x", "x", at(unit_id=2), driver="sunsynk"), None),                 # the second inverter behind the gateway
            (_bat("x", "x", at(port=503), driver="sunsynk"), None),
            (_bat("x", "x", at(map={"soc": 1}), driver="modbus_generic"), None),      # its registers described by hand: another part of it
            (_bat("x", "x", {"host": "10.0.0.9", "port": 502, "unit_id": 1, "serial": "bk11abc"}, driver="ecoflow_modbus"), "Eco"),
            (_bat("x", "x", {"sn": "BK11ABD"}, driver="ecoflow_stream"), None),
            (_bat("x", "x", {"device_id": "msa-280"}, driver="hoymiles"), "Hoy"),
            (_bat("x", "custom", entities={"soc": "sensor.soc", "power": "sensor.p2"}), None),
            (_bat("x", "custom", entities={"soc": "sensor.other", "power": "sensor.p"}), "Ent"),
            (_bat("sun", "x", at(), driver="sunsynk"), None)):                        # itself, edited
        assert same_battery(new, here) == name, new


def test_two_maps_on_one_device_and_a_new_battery_at_an_old_address_are_not_the_same():
    from hp.core.found import same_battery

    conn = {"host": "10.0.0.7", "port": 502, "unit_id": 1}
    here = {"g": _bat("g", "x", {**conn, "map": {"soc": 1}}, driver="modbus_generic")}
    assert same_battery(_bat("n", "x", {**conn, "map": {"soc": 2}}, driver="modbus_generic"), here) is None
    assert same_battery(_bat("n", "x", {**conn, "map": {"soc": 1}}, driver="modbus_generic"), here) == "G"
    here = {"a": _bat("a", "x", {**conn, "serial": "AAA1"}, driver="anker_modbus")}
    assert same_battery(_bat("n", "x", {**conn, "serial": "BBB2"}, driver="anker_modbus"), here) is None
    assert same_battery(_bat("n", "x", dict(conn), driver="anker_modbus"), here) == "A"
    # an Anker's Modbus serial lacks its last character: two of them may read the same, at two addresses
    assert same_battery(_bat("n", "x", {**conn, "host": "10.0.0.8", "serial": "AAA1"}, driver="anker_modbus"), here) is None


def test_a_meter_already_here_is_recognised_under_another_name():
    from hp.core.meters import same_meter

    here = {"m": {"meter_id": "m", "name": "Main", "kind": "anker_smart_meter_gen2", "connection": {"host": "10.0.0.3", "port": 502, "unit_id": 1}, "channels": []},
            "s": {"meter_id": "s", "name": "Shelly", "kind": "shelly", "channels": [{"entity": "sensor.a", "role": "grid"}, {"entity": "sensor.b", "role": "none"}]}}
    net = lambda kind, **kw: {"meter_id": "x", "kind": kind, "connection": {"host": "10.0.0.3", "port": 502, "unit_id": 1, **kw}}
    ent = lambda *c: {"meter_id": "x", "kind": "entities", "channels": [{"entity": e, "role": r} for e, r in c]}
    assert same_meter(net("anker_smart_meter_gen2"), here) == "Main"
    assert same_meter(net("anker_smart_meter_gen2", unit_id=2), here) is None and same_meter(net("opendtu"), here) is None
    assert same_meter(ent(("sensor.a", "grid")), here) == "Shelly"
    assert same_meter(ent(("sensor.a", "house")), here) is None and same_meter(ent(("sensor.b", "none")), here) is None
    assert same_meter({**here["m"]}, here) is None                                    # itself, edited


def test_where_a_batterys_commands_go():
    # #1012: a name, a sensor or a limit changes nothing; an address, a control or the way in does
    from core.found import another_battery, commanded_at
    a = _bat("a", "sungrow_sh", {"host": "10.0.0.5", "serial": "S1"}, driver="sungrow")
    assert commanded_at(a) == commanded_at({**a, "name": "New", "max_charge_w": 5, "entities": {"soc": "sensor.x"}})
    for other in ({"connection": {"host": "10.0.0.6"}}, {"connection": {"host": "10.0.0.5", "unit_id": 2}}, {"driver": "solis"},
                  {"entities": {"mode": "select.m"}}):
        assert commanded_at(a) != commanded_at({**a, **other}), other
    moved = {**a, "connection": {"host": "10.0.0.6", "serial": "S1"}}
    assert not another_battery(a, moved) and not another_battery(a, {**a, "connection": {"host": "10.0.0.6"}})
    assert another_battery(a, {**a, "connection": {"host": "10.0.0.5", "serial": "S2"}}) and another_battery(a, {**a, "driver": "solis"})


def test_batteries_given_each_others_address():
    from core.found import misplaced, same_serial

    def dev(driver, host, serial, **conn):
        return {"driver": driver, "connection": {"host": host, "serial": serial, **conn}}
    a, b = dev("anker_modbus", "10.0.0.1", "AZV1AAAA"), dev("anker_modbus", "10.0.0.2", "AZV1BBBB", port=503)
    assert misplaced({"a": a, "b": b}, {"a": "AZV1AAAA", "b": "AZV1BBBB"}) == ({}, [])
    moved, lost = misplaced({"a": a, "b": b}, {"a": "AZV1BBBB", "b": "AZV1AAAA"})
    assert moved["a"]["connection"] == {"host": "10.0.0.2", "serial": "AZV1AAAA", "port": 503} and not lost
    assert moved["b"]["connection"] == {"host": "10.0.0.1", "serial": "AZV1BBBB", "port": 503}
    # one has the other's address, which is at a new one: that one is looked for. The other need not answer where it was
    moved, lost = misplaced({"a": a, "b": b}, {"a": "AZV1BBBB"})
    assert list(moved) == ["b"] and lost == ["a"]
    # not answering, no serial known, or reached through a cloud: nothing is known of its place
    cloud = {"driver": "ecoflow_stream", "connection": {"sn": "BK11XXXX"}}
    assert misplaced({"a": a, "n": dev("anker_modbus", "10.0.0.3", None), "c": cloud}, {"n": "AZV1NNNN"}) == ({}, [])
    # (nor is one moved for a battery with no address, or for another battery of the same inverter, which answers with its serial)
    assert misplaced({"b": b, "c": cloud}, {"b": "BK11XXXX"}) == ({}, ["b"])
    assert misplaced({"a": a, "a2": dev("anker_modbus", "10.0.0.9", "AZV1AAAA")}, {"a2": "AZV1AAAA"}) == ({}, [])
    # another make at the other's address keeps its own port
    z = dev("zendure", "10.0.0.4", "ZEN12345", port=80)
    assert misplaced({"a": a, "z": z}, {"z": "AZV1AAAA"})[0]["a"]["connection"]["host"] == "10.0.0.4"
    assert "port" not in misplaced({"a": a, "z": z}, {"z": "AZV1AAAA"})[0]["a"]["connection"]
    # an Anker's serial without its last characters, or read as another model's (each pair turned round), is the same one
    assert same_serial("AZV1AAAB", "AZV1AAABC") and same_serial("ZA1VAABA", "AZV1AAAB") and same_serial("X1", "X1")
    assert not same_serial("AZV1AAAA", "AZV1AAAB") and not same_serial("AZ", "AZV1AAAB") and not same_serial(None, None) and not same_serial("", "A")
