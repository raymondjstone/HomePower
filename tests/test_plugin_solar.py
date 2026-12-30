"""Plug-in solar (#496-#498): an APsystems EZ1 and an OpenDTU read over their local APIs as meters with a solar channel, solar
inverters found in other integrations, and limiting their output while exporting does harm (core/curtail.py)."""
import asyncio
import json
from types import SimpleNamespace as NS

import aiohttp
import pytest

from one_loop import run
from core import curtail
from core.curtail import Held, Inverter, allowance, decide, held_dump, held_from, reason
from core.meters import integration_meters, meter_from_dict
from core.serde import ValidationError
from hp.drivers.apsystems_ez1 import Ez1Client, Ez1Error
from hp.drivers.opendtu import OpenDtuClient, OpenDtuError
from hp.meter_sources import EntityMeterSource, Ez1MeterSource, OpenDtuMeterSource, make_source


class Resp:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def json(self, content_type=None):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


# ---------------------------------------------------------------- the decisions
def test_allowance_and_reason():
    assert allowance(False, -5, 600) is None                      # the setting off (or paused): no reason at all
    assert allowance(True, -0.01, 600) == 0.0                     # exporting costs money: nothing may go out
    assert allowance(True, 0.15, 600) == 600.0 and allowance(True, None, None) is None and allowance(True, 0.1, 0) is None
    assert reason(-1, None) == "exporting costs money" and reason(0.1, 600) == "over the export limit (600 W)"


def test_held_is_kept_and_checked():
    assert held_from({"base": 800, "set_to": 300}) == Held(800.0, 300.0)
    assert held_from({"base": None, "set_to": 300}) == Held(None, 300.0)
    for bad in (None, {}, {"set_to": "x"}, {"set_to": float("nan")}, {"set_to": -1}, {"base": float("inf"), "set_to": 1}, "x"):
        assert held_from(bad) is None
    assert held_dump({"m": Held(None, 300)}) == {"m": {"base": None, "set_to": 300}}


def inv(mid="m", limit=800.0, solar=700.0, lo=30.0, hi=800.0):
    return Inverter(mid, limit, lo, hi, solar)


def test_a_cut_waits_for_two_checks_then_takes_only_the_excess():
    a, h, over = decide(0.0, -400.0, [inv()], {}, 0)                  # 400 W out while exporting costs money: wait once
    assert (a, h, over) == ([], {}, 1)
    a, h, over = decide(0.0, -400.0, [inv()], {}, over)
    assert a == [("m", 300)] and h == {"m": Held(800.0, 300)} and over == 2
    a, h2, over = decide(0.0, -10.0, [inv(limit=300, solar=300)], h, over)   # near zero now: nothing changes
    assert a == [] and h2 == h and over == 0
    a, h3, _ = decide(0.0, 100.0, [inv(limit=300, solar=300)], h, 0)          # still under what may go out: left
    assert a == [] and h3 == h


def test_a_raise_goes_up_in_steps_then_back_to_the_users_own():
    h = {"m": Held(800.0, 200)}
    a, h, over = decide(0.0, 400.0, [inv(limit=200, solar=200)], h, 1)    # importing 400 W: up by what is spare
    assert a == [("m", 525)] and h == {"m": Held(800.0, 525)} and over == 0
    a, h, _ = decide(0.0, 600.0, [inv(limit=525, solar=525)], h, 0)       # enough room: the user's own limit back
    assert a == [("m", 800.0)] and h == {}
    a, h, _ = decide(0.0, 800.0, [inv(limit=None, solar=100)], {"m": Held(None, 100)}, 0)   # it had none readable: its most
    assert a == [("m", 800.0)] and h == {}
    a, h, _ = decide(0.0, 170.0, [inv(limit=200, solar=200, hi=5000)], {"m": Held(5000.0, 200)}, 0)  # a step too small to send
    assert a == [] and h == {"m": Held(5000.0, 200)}
    two = {"a": Held(800.0, 100), "b": Held(800.0, 100)}
    a, h, _ = decide(0.0, 775.0, [inv("a", 100, 100), inv("b", 100, 100)], two, 0)    # room for one only: the other waits
    assert a == [("a", 800.0)] and h == {"b": Held(800.0, 100)}


def test_no_reason_puts_everything_back_and_no_reading_changes_nothing():
    h = {"m": Held(600.0, 200), "gone": Held(800.0, 100)}
    a, h2, over = decide(None, -500.0, [inv(limit=200)], h, 3)
    assert a == [("m", 600.0)] and h2 == {"gone": Held(800.0, 100)} and over == 0      # (a meter not read now stays held)
    a, h2, over = decide(0.0, None, [inv(limit=200)], {"m": Held(600.0, 200)}, 1)
    assert a == [] and h2 == {"m": Held(600.0, 200)} and over == 1


def test_a_limit_the_user_changed_is_theirs():
    a, h, _ = decide(None, 0.0, [inv(limit=650)], {"m": Held(800.0, 200)}, 0)
    assert a == [] and h == {}                                          # not put back: theirs now


def test_several_inverters_share_a_cut_biggest_first_and_one_at_its_lowest_is_skipped():
    invs = [inv("small", limit=300, solar=100, hi=300), inv("big", solar=700), inv("low", limit=30, solar=30)]
    a, h, _ = decide(0.0, -750.0, invs, {}, 1)
    assert a == [("big", 30), ("small", 30)] and set(h) == {"big", "small"}
    a, _h, _ = decide(0.0, -750.0, [inv("zero", hi=0)], {}, 1)          # an inverter whose size is unknown: left alone
    assert a == []


# ---------------------------------------------------------------- the meters
def test_an_ez1_and_an_opendtu_meter_are_checked():
    m = meter_from_dict({"meter_id": "ez", "name": "Balcony", "kind": "apsystems_ez1", "connection": {"host": " 10.0.0.8 ", "unit_id": 3}})
    assert m["connection"] == {"host": "10.0.0.8", "port": 8050} and m["channels"] == [
        {"key": "pv", "role": "solar", "invert": False, "label": "Solar output (both panels)"}]
    d = meter_from_dict({"meter_id": "d", "name": "DTU", "kind": "opendtu", "connection": {"host": "fe80::1", "password": " p w "}})
    assert d["connection"] == {"host": "fe80::1", "port": 80, "password": " p w "}       # a password is kept exactly as typed
    assert "password" not in meter_from_dict({"meter_id": "d", "name": "DTU", "kind": "opendtu", "connection": {"host": "h"}})["connection"]
    with pytest.raises(ValidationError, match="IP address is required"):
        meter_from_dict({"meter_id": "ez", "name": "B", "kind": "apsystems_ez1", "connection": {}})
    with pytest.raises(ValidationError, match="address or a host name"):
        meter_from_dict({"meter_id": "ez", "name": "B", "kind": "apsystems_ez1", "connection": {"host": "10.0.0.8/evil"}})
    assert meter_from_dict({"meter_id": "ez", "name": "B", "kind": "apsystems_ez1", "connection": {"host": "ez1_balcony.lan"}})
    old_anker = {"meter_id": "a", "name": "A", "kind": "anker_smart_meter_gen2", "connection": {"host": "meter at home"}}
    assert meter_from_dict(old_anker)["connection"]["host"] == "meter at home"     # saved before the check: still loads
    with pytest.raises(ValidationError, match="password is not valid"):
        meter_from_dict({"meter_id": "d", "name": "D", "kind": "opendtu", "connection": {"host": "h", "password": "x" * 65}})
    with pytest.raises(ValidationError, match="password is not valid"):
        meter_from_dict({"meter_id": "d", "name": "D", "kind": "opendtu", "connection": {"host": "h", "password": 5}})


def test_an_output_limit_entity_is_checked():
    base = {"meter_id": "p", "name": "Plug-in", "kind": "entities", "channels": [{"entity": "sensor.pv", "role": "solar"}]}
    m = meter_from_dict({**base, "limit_entity": "number.pv_limit", "rated_w": "600"})
    assert m["limit_entity"] == "number.pv_limit" and m["rated_w"] == 600
    assert "rated_w" not in meter_from_dict({**base, "limit_entity": "input_number.lim", "rated_w": ""})
    assert "limit_entity" not in meter_from_dict({**base, "limit_entity": ""})
    with pytest.raises(ValidationError, match="must be a number entity"):
        meter_from_dict({**base, "limit_entity": "switch.pv"})
    with pytest.raises(ValidationError, match="needs a solar sensor"):
        meter_from_dict({**base, "channels": [{"entity": "sensor.grid", "role": "grid"}], "limit_entity": "number.pv_limit"})
    with pytest.raises(ValidationError, match="most output"):
        meter_from_dict({**base, "limit_entity": "number.pv_limit", "rated_w": 5})


def test_solar_inverters_in_other_integrations_are_found():
    e = lambda eid, uid, platform, dev, **kw: {"entity_id": eid, "unique_id": uid, "platform": platform, "device_id": dev, **kw}
    sensors = [
        e("sensor.hms_power", "116180000001_ch0_Power", "mqtt", "h1", device_name="HMS-800W-2T", device_model="HMS-800W-2T"),
        e("sensor.hms_dc", "116180000001_ch1_Power", "mqtt", "h1"),                       # a panel input: not the AC side
        e("number.hms_limit", "116180000001_limit_nonpersistent_absolute", "mqtt", "h1", domain="number"),
        e("number.hms_limit_p", "116180000001_limit_persistent_absolute", "mqtt", "h1", domain="number"),   # never the EEPROM one
        e("sensor.ahoy_pac", "1141a2b3c4d5_ch0_P_AC", "mqtt", "h2", device_name="Ahoy HM-600"),
        e("sensor.other_mqtt", "kitchen_ch0_power", "mqtt", "h3"),                         # not a serial: someone else's
        e("sensor.ez1_total", "E17000123_total_power", "apsystems", "a1", device_name="EZ1"),
        e("number.ez1_limit", "E17000123_output_limit", "apsystems", "a1", domain="number"),
        e("sensor.dtu_a", "hoymiles_x_sgs_data[0].active_power", "hoymiles_wifi", "w1", device_name="DTU"),
        e("sensor.dtu_b", "hoymiles_x_sgs_data[1].active_power", "hoymiles_wifi", "w1"),
        e("sensor.dtu_all", "hoymiles_x_dtu_power", "hoymiles_wifi", "w1"),               # the sum: would count twice
        e("number.dtu_lim", "hoymiles_x_limit_power_mypower", "hoymiles_wifi", "w1", domain="number"),
        e("sensor.ps_pv1", "ecoflow-api-HW51-20-1-pv1InputWatts", "ecoflow_cloud", "p1", device_name="PowerStream", device_model="PowerStream"),
        e("sensor.ps_pv2", "ecoflow-api-HW51-20-1-pv2InputWatts", "ecoflow_cloud", "p1", device_model="PowerStream"),
        e("sensor.ps_out", "ecoflow-api-HW51-20-1-invOutputWatts", "ecoflow_cloud", "p1", device_model="PowerStream"),   # solar + battery
        e("sensor.envoy_now", "122233334444_production", "enphase_envoy", "n1", device_name="Envoy"),
        e("sensor.envoy_today", "122233334444_daily_production", "enphase_envoy", "n1"),
        e("number.lonely", "E1_output_limit", "apsystems", "a9", domain="number"),        # a limit with no solar sensor: no meter
        e("sensor.nodev", "E2_total_power", "apsystems", None),
    ]
    found = {f["ha_device"]: f for f in integration_meters(sensors)}
    assert set(found) == {"h1", "h2", "a1", "w1", "p1", "n1"}
    assert [c["entity"] for c in found["h1"]["channels"]] == ["sensor.hms_power"] and found["h1"]["limit_entity"] == "number.hms_limit"
    assert found["h2"]["source"] == "OpenDTU / AhoyDTU (MQTT)" and "limit_entity" not in found["h2"]
    assert found["a1"]["limit_entity"] == "number.ez1_limit"
    assert [c["entity"] for c in found["w1"]["channels"]] == ["sensor.dtu_a", "sensor.dtu_b"] and "limit_entity" not in found["w1"]
    assert [c["entity"] for c in found["p1"]["channels"]] == ["sensor.ps_pv1", "sensor.ps_pv2"]       # its solar inputs only
    assert all(c["role"] == "solar" for f in found.values() for c in f["channels"])
    assert all(meter_from_dict({**f, "meter_id": "x"}) for f in found.values())           # ready to save as they are
    twice = integration_meters([sensors[0], sensors[0]])
    assert len(twice[0]["channels"]) == 1


def test_ecoflow_cloud_meters_panels_and_loads_are_found():
    """EcoFlow-Cloud's unique ids turn ".", "_" and "[" "]" into "-" (#658): an app-login Smart Meter, the Smart Home Panels
    and the OCEAN Smart Panel on the grid (#661, #662), a WAVE 3 and a Smart Generator as circuits (#663, #664)."""
    e = lambda eid, uid, dev, model, **kw: {"entity_id": eid, "unique_id": uid, "platform": "ecoflow_cloud", "device_id": dev,
                                            "device_model": model, "device_name": model, **kw}
    sensors = [
        e("sensor.sm_total", "ecoflow-M9-254-21-totalPower", "m9", "SMART_METER"),
        e("sensor.sm_l1", "ecoflow-M9-254-21-powerL1", "m9", "SMART_METER"),                     # one phase: not the grid
        e("sensor.shp2_grid", "ecoflow-api-HD31-'wattInfo-gridWatt'", "s2", "Smart Home Panel 2"),
        e("sensor.shp2_out", "ecoflow-api-HD31-'wattInfo-allHallWatt'", "s2", "Smart Home Panel 2"),
        e("sensor.shp3_grid", "ecoflow-HD71-shp-grid-pwr", "s3", "SMART_HOME_PANEL_3"),
        e("sensor.shp3_l1", "ecoflow-HD71-shp-grid-l1-pwr", "s3", "SMART_HOME_PANEL_3"),        # a leg: not the whole grid
        e("sensor.op_grid", "ecoflow-HR61-shp-grid-pwr", "op", "OCEAN_SMART_PANEL"),
        e("sensor.opi_grid", "ecoflow-HR51-ocean-grid-pwr", "oi", "OCEAN_PRO"),                  # reads ~1.8x high: never
        e("sensor.wave_in", "ecoflow-KT21-pow-get-ac-in", "w3", "WAVE_3"),
        e("sensor.wave_out", "ecoflow-KT21-pow-get-ac", "w3", "WAVE_3"),
        e("sensor.gen_total", "ecoflow-DG11-pd-totalPower", "g1", "SMART_GENERATOR"),
        e("sensor.gen_ac", "ecoflow-DG11-pd-acPower", "g1", "SMART_GENERATOR"),
        e("sensor.dp3_in", "ecoflow-MR51-pow-get-ac-in", "d3", "DELTA_PRO_3"),                   # a battery's AC in: not a WAVE
    ]
    found = {f["ha_device"]: [(c["entity"], c["role"], c["label"]) for c in f["channels"]] for f in integration_meters(sensors)}
    assert found == {
        "m9": [("sensor.sm_total", "grid", "Grid")], "s2": [("sensor.shp2_grid", "grid", "Grid")],
        "s3": [("sensor.shp3_grid", "grid", "Grid")], "op": [("sensor.op_grid", "grid", "Grid")],
        "w3": [("sensor.wave_in", "circuit", "Air conditioner (AC in)")], "g1": [("sensor.gen_total", "circuit", "Generator output")]}
    assert all(meter_from_dict({**f, "meter_id": "x"}) for f in integration_meters(sensors))


# ---------------------------------------------------------------- the EZ1
class FakeEz1:
    def __init__(self):
        self.limit, self.asked, self.fail = "800", [], {}
        self.info = {"deviceId": "E17000123", "devVer": "EZ1 1.7.0", "minPower": "30", "maxPower": "800"}

    def get(self, url, params=None, headers=None, timeout=None):
        path = url.split(":8050", 1)[1]
        self.asked.append((path, params))
        if path in self.fail:
            f = self.fail[path]
            if isinstance(f, BaseException):
                raise f
            return f
        if path == "/getOutputData":
            return Resp(200, {"data": {"p1": "120.5", "p2": 99, "e1": 0.3, "e2": "0.2", "te1": "10.25", "te2": 9}, "message": "SUCCESS"})
        if path == "/getDeviceInfo":
            return Resp(200, {"data": dict(self.info), "message": "SUCCESS"})
        if path == "/getMaxPower":
            return Resp(200, {"data": {"maxPower": self.limit}, "message": "SUCCESS"})
        if path == "/setMaxPower":
            self.limit = str(params["p"])
            return Resp(200, {"data": {"maxPower": self.limit}, "message": "SUCCESS"})
        return Resp(404, {})


def test_the_ez1_client():
    fake = FakeEz1()
    c = Ez1Client(fake, "10.0.0.8")
    assert run(c.output()) == (219.5, {"input_w": [120.5, 99.0], "today_kwh": 0.5, "lifetime_kwh": 19.25})
    assert run(c.device()) == {"model": "APsystems EZ1", "serial": "E17000123", "firmware": "EZ1 1.7.0", "min_w": 30, "max_w": 800}
    run(c.set_limit(300.4))
    assert run(c.limit()) == 300 and fake.asked[-2] == ("/setMaxPower", {"p": 300})
    fake.info = {}
    assert run(c.device()) == {"model": "APsystems EZ1", "serial": None, "firmware": None, "min_w": 30, "max_w": 800}
    fake.limit = "x"
    assert run(c.limit()) is None
    fake.fail["/getOutputData"] = Resp(200, {"data": {}, "message": "SUCCESS"})
    assert run(c.output()) == (None, {"input_w": [None, None]})
    for f, msg in ((Resp(500, {}), "HTTP 500"), (Resp(200, {"message": "FAILED"}), "FAILED"), (Resp(200, ["x"]), "not the EZ1"),
                   (Resp(200, {"data": [1], "message": "SUCCESS"}), "without its data"), (Resp(200, ValueError("bad")), "Local Mode"),
                   (aiohttp.ClientError("refused"), "refused"), (asyncio.TimeoutError(), "getOutputData: no answer in time\\. Is Local Mode"),
                   (aiohttp.ClientError(), "the request failed \\(ClientError\\)")):     # never only the exception's name (#550)
        fake.fail["/getOutputData"] = f
        with pytest.raises(Ez1Error, match=msg):
            run(c.output())
    assert Ez1Client(fake, "fe80::2").base == "http://[fe80::2]:8050"


def test_an_ez1_meter_reads_its_solar_and_its_limit():
    fake = FakeEz1()
    m = meter_from_dict({"meter_id": "ez", "name": "Balcony", "kind": "apsystems_ez1", "connection": {"host": "10.0.0.8"}})
    src = make_source(None, m, session=fake)
    assert isinstance(src, Ez1MeterSource) and src.can_limit()
    r = run(src.read())
    assert r.online and r.solar_w == 219.5 and r.info["serial"] == "E17000123" and r.info["lifetime_kwh"] == 19.25
    run(src.read())
    assert [p for p, _ in fake.asked].count("/getDeviceInfo") == 1                    # its details once an hour
    assert run(src.limit_get()) == (800, 30.0, 800.0)
    run(src.limit_set(250))
    assert fake.limit == "250"
    src2 = make_source(None, m, session=fake)
    fake.fail["/getDeviceInfo"] = aiohttp.ClientError("busy")
    assert run(src2.read()).online                                                   # (only its details missing)
    del fake.fail["/getDeviceInfo"]
    assert run(src2.limit_get())[2] == 800.0                                         # the range read when first needed
    fake.fail["/getOutputData"] = aiohttp.ClientError("no route")
    r = run(src.read())
    assert not r.online and "no route" in r.error
    r = run(src.read())
    assert "trying again in" in r.error                                              # not asked every cycle
    assert run(src.read(force=True)).error.startswith("/getOutputData")
    run(src.close())


# ---------------------------------------------------------------- OpenDTU
class FakeDtu:
    def __init__(self):
        self.asked, self.fail, self.pct = [], {}, {"116180000001": 100.0, "116180000002": 100.0}
        self.live = {"inverters": [{"serial": "116180000001", "name": "West", "reachable": True,
                                    "AC": {"0": {"Power": {"v": 300.0}}}},
                                   {"serial": "116180000002", "name": "East", "reachable": False, "AC": {"0": {"Power": {"v": 100}}}}],
                     "total": {"Power": {"v": 400.0}, "YieldDay": {"v": 1234}, "YieldTotal": {"v": 56.789}}}

    def request(self, method, url, data=None, headers=None, timeout=None):
        auth = (headers or {}).get("Authorization")
        path = url.split(":80", 1)[1]
        self.asked.append((method, path, data, auth))
        if path in self.fail:
            f = self.fail[path]
            if isinstance(f, BaseException):
                raise f
            return f
        if path == "/api/livedata/status":
            return Resp(200, self.live)
        if path == "/api/limit/status":
            return Resp(200, {s: {"limit_relative": p, "max_power": 800 if s.endswith("1") else 400, "limit_set_status": "Ok"}
                              for s, p in self.pct.items()} | {"bad": "x", "nosize": {"limit_relative": 5, "max_power": 0}})
        if path == "/api/limit/config":
            body = json.loads(data["data"])
            if auth != "Basic YWRtaW46c2VjcmV0":         # (admin:secret)
                return Resp(401, None)
            self.pct[body["serial"]] = body["limit_value"]
            return Resp(200, {"type": "success", "message": "Settings saved!"})
        return Resp(404, None)


def test_the_opendtu_client():
    fake = FakeDtu()
    c = OpenDtuClient(fake, "10.0.0.9")
    power, info = run(c.live())
    assert power == 400.0 and info == {"model": "OpenDTU", "inverters": ["West", "East"], "serial": "116180000001, 116180000002",
                                       "reachable": 1, "today_kwh": 1.234, "lifetime_kwh": 56.79}
    del fake.live["total"]
    assert run(c.live())[0] == 400.0                                                  # each inverter's AC side added up
    fake.live = {"inverters": [{"name": "x"}]}
    assert run(c.live()) == (None, {"model": "OpenDTU", "inverters": ["x"], "serial": None, "reachable": 0})
    assert run(c.limits()) == {"116180000001": (100.0, 800.0), "116180000002": (100.0, 400.0)}
    with pytest.raises(OpenDtuError, match="admin password"):
        run(c.set_limit("116180000001", 50))
    bad = OpenDtuClient(fake, "10.0.0.9", password="wrong")
    with pytest.raises(OpenDtuError, match="refused HomePower's login"):
        run(bad.set_limit("116180000001", 50))
    ok = OpenDtuClient(fake, "10.0.0.9", password="secret")
    run(ok.set_limit("116180000001", 150))
    assert fake.pct["116180000001"] == 100.0 and json.loads(fake.asked[-1][2]["data"])["limit_type"] == 1     # non-persistent
    fake.fail["/api/limit/config"] = Resp(200, {"type": "warning", "message": "Invalid inverter"})
    with pytest.raises(OpenDtuError, match="Invalid inverter"):
        run(ok.set_limit("x", 10))
    for f, msg in ((Resp(500, None), "HTTP 500"), (Resp(200, ["x"]), "not OpenDTU's API"), (aiohttp.ClientError("gone"), "gone"), (asyncio.TimeoutError(), "status: no answer in time$")):
        fake.fail["/api/livedata/status"] = f
        with pytest.raises(OpenDtuError, match=msg):
            run(c.live())
    fake.fail["/api/limit/status"] = Resp(200, ["x"])
    assert run(c.limits()) == {}
    assert OpenDtuClient(fake, "fe80::3", 8080).base == "http://[fe80::3]:8080"


def test_an_opendtu_meter_shares_a_limit_out_by_size():
    fake = FakeDtu()
    m = meter_from_dict({"meter_id": "d", "name": "DTU", "kind": "opendtu", "connection": {"host": "10.0.0.9", "password": "secret"}})
    src = make_source(None, m, session=fake)
    assert isinstance(src, OpenDtuMeterSource) and src.can_limit()
    r = run(src.read())
    assert r.online and r.solar_w == 400.0 and r.info["inverters"] == ["West", "East"]
    assert run(src.limit_get()) == (1200.0, 36.0, 1200.0)
    run(src.limit_set(600))
    assert fake.pct == {"116180000001": 50.0, "116180000002": 50.0}
    assert not make_source(None, {**m, "connection": {"host": "h"}}, session=fake).can_limit()    # no password: cannot limit
    fake.pct = {}
    assert run(src.limit_get()) == (None, 0.0, 0.0)
    with pytest.raises(OpenDtuError, match="no inverter"):
        run(src.limit_set(100))


# ---------------------------------------------------------------- a limit through a number entity
class FakeHass:
    def __init__(self, states):
        self.st, self.calls = states, []
        self.states = NS(get=lambda e: self.st.get(e))
        self.services = NS(async_call=self._call)

    async def _call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, data))


def ent_meter(**kw):
    return meter_from_dict({"meter_id": "p", "name": "Plug-in", "kind": "entities", "channels": [{"entity": "sensor.pv", "role": "solar"}],
                            "limit_entity": "number.lim", **kw})


def test_a_limit_through_a_number_entity_in_w_kw_or_percent():
    hass = FakeHass({"number.lim": NS(state="600", attributes={"unit_of_measurement": "W", "min": 0, "max": 800, "step": 1})})
    src = EntityMeterSource(hass, ent_meter())
    assert src.can_limit() and not EntityMeterSource(hass, {**ent_meter(), "limit_entity": ""}).can_limit()
    assert run(src.limit_get()) == (600.0, 24.0, 800.0)                    # (its lowest: 3 % of its size, not 0 W)
    run(src.limit_set(1000))
    assert hass.calls[-1] == ("number", "set_value", {"entity_id": "number.lim", "value": 800})              # within its range
    hass.st["number.lim"] = NS(state="0.6", attributes={"unit_of_measurement": "kW", "step": 0.05})
    assert run(src.limit_get()) == (600.0, 18.0, 600.0)                    # (no max: what it is now)
    run(src.limit_set(333))
    assert hass.calls[-1][2]["value"] == 0.35
    hass.st["number.lim"] = NS(state="nan", attributes={"unit_of_measurement": "W", "max": "inf"})
    assert run(src.limit_get()) == (None, 0.0, 0.0)                         # neither a reading nor a range: never NaN or infinity
    hass.st["number.lim"] = NS(state="50", attributes={"unit_of_measurement": "%", "max": "x"})
    with pytest.raises(curtail.CurtailError, match="most output"):
        run(src.limit_get())
    src = EntityMeterSource(hass, ent_meter(rated_w=800))
    assert run(src.limit_get()) == (400.0, 24.0, 800.0)
    run(src.limit_set(200))
    assert hass.calls[-1][2]["value"] == 25.0
    hass.st["number.lim"] = NS(state="what", attributes={"unit_of_measurement": "%"})
    assert run(src.limit_get())[0] is None
    hass.st["number.lim"] = NS(state="5", attributes={"unit_of_measurement": "A"})
    with pytest.raises(curtail.CurtailError, match="not W, kW or %"):
        run(src.limit_get())
    hass.st["number.lim"] = NS(state="unavailable", attributes={})
    with pytest.raises(curtail.CurtailError, match="has no value"):
        run(src.limit_set(100))
    del hass.st["number.lim"]
    with pytest.raises(curtail.CurtailError, match="has no value"):
        run(src.limit_get())
    hass.st["number.lim"] = NS(state="500", attributes={"max": float("nan")})          # no unit: W
    assert run(src.limit_get()) == (500.0, 24.0, 800.0)                                # (its rated_w as its most)
    hass.st["number.lim"] = NS(state="500", attributes={"unit_of_measurement": "W", "min": 100, "max": 800})
    assert run(src.limit_get()) == (500.0, 100.0, 800.0)                               # its own lowest, when higher


# ---------------------------------------------------------------- docs/solar
def test_every_way_in_has_its_page_in_docs_solar():
    import os
    import re

    from pathlib import Path

    from core.meters import KINDS, _OTHER_INTEGRATIONS

    docs = os.path.join(os.path.dirname(__file__), "..", "docs", "solar")
    pages = {f: Path(docs, f).read_text(encoding="utf-8") for f in os.listdir(docs) if f.endswith(".md")}
    index = pages["README.md"]
    for kind, k in KINDS.items():
        if k.get("limit") or kind == "entities":       # the plug-in solar kinds, and any kit through sensors
            assert sum(f"Kind `{kind}`" in t for t in pages.values()) == 1, kind
    for spec in _OTHER_INTEGRATIONS:
        if all(role == "solar" for _rx, _label, role in spec["channels"]):
            assert any(f"platform `{spec['platform']}`" in t for t in pages.values()), spec["platform"]
    for f, text in pages.items():
        if f != "README.md":
            assert f"]({f})" in index, f"{f} is not listed in docs/solar/README.md"
        for link in re.findall(r"\]\(([^)#:]+\.md)\)", text):
            assert os.path.exists(os.path.join(docs, link)), f"{f} links to {link}, which is not there"


def test_an_inverter_with_no_reading_is_cut_from_its_limit_not_to_its_lowest():
    a, h, _ = decide(0.0, -400.0, [inv(solar=None)], {}, 1)       # no solar reading: as if giving its whole limit (800 W)
    assert a == [("m", 400)] and h == {"m": Held(800.0, 400)}


def test_an_ez1_that_does_not_answer_at_night_is_asleep_not_gone():
    fake = FakeEz1()
    m = meter_from_dict({"meter_id": "ez", "name": "Balcony", "kind": "apsystems_ez1", "connection": {"host": "10.0.0.8"}})
    sun = {"now": (True, -10.0)}
    src = Ez1MeterSource(m, fake, lambda: sun["now"])
    fake.fail["/getOutputData"] = aiohttp.ClientError("no route")
    r = run(src.read())
    assert r.online and r.solar_w == 0 and r.info["asleep"] and not r.error          # 0 W of solar, no alert
    assert run(src.read()).info["asleep"]                                           # (while waiting to ask again too)
    sun["now"] = (False, 3.0)
    assert run(src.read(force=True)).info["asleep"]                                 # just after dawn, not up yet (never read)
    del fake.fail["/getOutputData"]
    assert run(src.read(force=True)).solar_w == 219.5
    fake.fail["/getOutputData"] = aiohttp.ClientError("no route")
    r = run(src.read(force=True))
    assert not r.online and "no route" in r.error                                   # stopped while making power: a failed read
    src._last_w = 12.0
    assert run(src.read(force=True)).info["asleep"]                                 # faded out at dusk, the sun low: asleep
    sun["now"] = (False, 40.0)
    assert not run(src.read(force=True)).online                                     # the sun high: a failed read
    sun["now"] = (False, None)
    assert not run(src.read(force=True)).online                                     # no elevation to go by: only below the horizon
    src.night = lambda: 1 / 0
    assert not run(src.read(force=True)).online                                     # no sun to go by: as before
    src.night = lambda: (True, -20.0)
    r = run(src.probe())
    assert not r.online and "no route" in r.error and "may be asleep" in r.error       # Test: the real failure, and why
    assert run(src.read(force=True)).info["asleep"]                                 # (the loop's reading as before)
    src.night = lambda: (False, 50.0)
    assert "may be asleep" not in run(src.probe()).error
    del fake.fail["/getOutputData"]
    assert run(src.probe()).solar_w == 219.5
    fake.fail["/getOutputData"] = aiohttp.ClientError("no route")
    st = {"state": "below_horizon", "attributes": {"elevation": -4.5}}
    hass = NS(states=NS(get=lambda e: NS(**st) if e == "sun.sun" else None))
    src = make_source(hass, m, session=fake)
    assert src.night() == (True, -4.5) and run(src.read()).info["asleep"]
    st.update(state="above_horizon", attributes={"elevation": "x"})
    assert src.night() == (False, None)
    assert make_source(NS(states=NS(get=lambda e: None)), m, session=fake).night() == (False, None)


def test_an_ipv6_address_with_a_zone_goes_into_the_web_address_escaped():
    assert Ez1Client(None, "fe80::1%eth0").base == "http://[fe80::1%25eth0]:8050"
    assert OpenDtuClient(None, "fe80::2").base == "http://[fe80::2]:80"
    assert OpenDtuClient(None, "[fe80::2]", 81).base == "http://[fe80::2]:81"


# ---------------------------------------------------------------- a Zendure SolarFlow with no battery pack (#502)
class FakeSolarFlow:
    def __init__(self):
        self.props = {"solarInputPower": 420, "outputHomePower": 400, "outputLimit": 800, "inverseMaxPower": 800, "packNum": 0}
        self.packs, self.asked, self.fail = [], [], None

    def request(self, method, url, json=None, headers=None, timeout=None):
        path = url.split(":80", 1)[1]
        self.asked.append((method, path, json))
        if self.fail is not None:
            if isinstance(self.fail, BaseException):
                raise self.fail
            return self.fail
        if path == "/properties/report":
            return Resp(200, {"sn": "SF800ABC", "product": "SolarFlow 800", "properties": dict(self.props), "packData": self.packs})
        if path == "/properties/write":
            assert json["sn"] == "SF800ABC"
            self.props.update(json["properties"])
            return Resp(200, {})
        return Resp(404, {})


def test_a_solarflow_with_no_battery_is_a_solar_inverter():
    from hp.drivers.zendure import ZendureSolarClient, ZendureSolarError
    from hp.meter_sources import ZendureSolarSource
    fake = FakeSolarFlow()
    m = meter_from_dict({"meter_id": "sf", "name": "Balcony", "kind": "zendure_solarflow_solar", "connection": {"host": "10.0.0.9"}})
    assert m["connection"] == {"host": "10.0.0.9", "port": 80} and m["channels"][0]["role"] == "solar"
    kept = meter_from_dict({**m, "connection": {"host": "10.0.0.9", "serial": " SF1 ", "mac": "a1b2c3d4e5f6"}})["connection"]
    assert kept == {"host": "10.0.0.9", "port": 80, "serial": "SF1", "mac": "A1B2C3D4E5F6"}            # its identity (#503)
    assert "mac" not in meter_from_dict({**m, "connection": {"host": "10.0.0.9", "mac": "nope"}})["connection"]
    src = make_source(None, m, session=fake)
    assert isinstance(src, ZendureSolarSource) and src.can_limit()
    r = run(src.read())
    assert r.online and r.solar_w == 400 and r.info["serial"] == "SF800ABC" and r.info["model"] == "Zendure SolarFlow 800"
    assert r.info["panels_w"] == 420
    assert run(src.limit_get()) == (800, 0.0, 800.0)
    run(src.limit_set(300.4))
    assert fake.asked[-1] == ("POST", "/properties/write", {"sn": "SF800ABC", "properties": {"outputLimit": 300, "smartMode": 1}})
    fake.props.update(outputHomePower=None, inverseMaxPower=0)
    assert run(src.read(force=True)).solar_w == 420                                     # no AC figure: its panels'
    assert run(src.limit_get())[2] == 800.0
    c = ZendureSolarClient(fake, "10.0.0.9")
    run(c.set_limit(100))                                                              # its serial asked first
    assert [p for _m, p, _b in fake.asked[-2:]] == ["/properties/report", "/properties/write"]
    # with a battery pack it is a battery: refused, never read as solar
    fake.packs = [{"sn": "AB1", "socLevel": 50}]
    with pytest.raises(ZendureSolarError, match="With a battery"):
        run(c.output())
    fake.packs, fake.props["packNum"] = [], 1
    r = run(src.read(force=True))
    assert not r.online and "battery pack" in r.error
    for f, msg in ((Resp(500, {}), "HTTP 500"), (Resp(200, {"sn": "x"}), "without its properties"), (Resp(200, ValueError("bad")), "HEMS"),
                   (aiohttp.ClientError("refused"), "refused")):
        fake.fail = f
        with pytest.raises(ZendureSolarError, match=msg):
            run(c.output())
    assert ZendureSolarClient(fake, "fe80::2").base == "http://[fe80::2]:80"


def test_a_zendure_ha_device_is_solar_only_with_no_pack():
    e = lambda eid, uid, dev, **kw: {"entity_id": eid, "unique_id": uid, "platform": "zendure_ha", "device_id": dev, **kw}
    sensors = [
        e("sensor.sf800_solar_input_power", "solarflow_800_solar_input_power", "z1", device_name="SolarFlow 800"),
        e("sensor.sf800_pack_num", "solarflow_800_pack_num", "z1", state="0"),
        e("number.sf800_output_limit", "solarflow_800_output_limit", "z1", domain="number"),      # (not offered: may be flash)
        e("sensor.hyper_solar_input_power", "hyper_2000_solar_input_power", "z2", device_name="Hyper 2000"),
        e("sensor.hyper_pack_num", "hyper_2000_pack_num", "z2", state="2"),                         # a battery
        e("sensor.sf2_solar_input_power", "sf2_solar_input_power", "z3", device_name="SF2"),
        e("sensor.sf2_pack_num", "sf2_pack_num", "z3", state="unknown"),                            # not known: not offered
        e("sensor.sf3_solar_input_power", "sf3_solar_input_power", "z4", device_name="SF3"),         # no count at all
    ]
    found = integration_meters(sensors)
    assert [f["ha_device"] for f in found] == ["z1"] and "limit_entity" not in found[0]
    assert found[0]["channels"] == [{"entity": "sensor.sf800_solar_input_power", "label": "Solar input", "role": "solar", "invert": False}]
    assert found[0]["source"] == "Zendure-HA integration"


def test_solar_turned_down_comes_back_for_what_a_battery_runs():
    """The grid stays at nothing while a battery on its own control runs the house: it was drained with the sun held back (#1055)."""
    def day(own_use):
        soc, limit, held, over, sets, bat = 100.0, 2500.0, {}, 0, 0, 0.0
        for t in range(600):                                      # five hours of half minutes, the house at 1.5 kW after the first
            house, pv = 300.0 if t < 120 else 1500.0, min(2200.0, limit)
            net = house - pv
            bat = -min(3000.0, net) if net > 0 and soc > 10 else min(3000.0, -net) if net < 0 and soc < 100 else 0.0
            soc = max(0.0, min(100.0, soc + bat / 120 / 5000 * 100))
            use = max(0.0, -bat) if own_use else 0.0
            acts, held, over = curtail.decide(0.0, house - pv + bat, [curtail.Inverter("m", limit, 30.0, 2500.0, pv)], held, over, use)
            for _mid, watts in acts:
                limit, sets = watts, sets + 1
        return soc, sets
    assert day(False)[0] < 15
    soc, sets = day(True)
    assert soc > 90 and sets < 10, (soc, sets)


def test_the_inverter_at_its_limit_is_raised_first():
    """#1212: the room went to one that cloud kept well under its limit, which gave nothing more for it."""
    held = {"cloudy": Held(5000.0, 2250.0), "held": Held(480.0, 250.0), "gone": Held(800.0, 100.0)}
    invs = [Inverter("cloudy", 2250, 0, 5000, 900.0), Inverter("held", 250, 0, 1500, 250.0)]
    acts, left, _ = decide(0.0, 400.0, invs, held, 0)
    assert acts == [("held", 480.0)] and set(left) == {"cloudy", "gone"}
    acts, _, _ = decide(0.0, 900.0, invs, held, 0)
    assert [m for m, _ in acts] == ["held", "cloudy"]                # and what is left over still raises the other
