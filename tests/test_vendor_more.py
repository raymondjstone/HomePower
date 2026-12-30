"""HomeWizard Plug-In Battery (#451), Hoymiles over MQTT (#457), Tesla Powerwall through Tesla Fleet entities (#452), and the
entity strategies for the Anker Solix integration (#450) and GoodWe (#462)."""
import json
import time
from types import SimpleNamespace as NS

import pytest

from one_loop import run
from core import strategies
from core.models import Capabilities, Desired, DeviceConfig, Mode
from hp.drivers import hoymiles as hoy
from hp.drivers.homewizard_battery import BOTH, HomeWizardBatteryDriver
from hp.drivers.hoymiles import HoymilesDriver, HoymilesError
from hp.drivers.powerwall import PowerwallDriver, PowerwallError

from test_vendor_http import FakeServer, Resp

ALL = frozenset(Mode)


def cfg(driver, conn=None, modes=ALL, extra=None, max_c=2000, max_d=2000, min_soc=10):
    return DeviceConfig("b", "Battery", driver, Capabilities(5000, max_c, max_d, min_soc, supported_modes=modes),
                        extra={"driver": driver, "connection": dict(conn or {}), **(extra or {})})


# ---------------------------------------------------------------- HomeWizard
class FakeHw(FakeServer):
    def __init__(self):
        super().__init__()
        self.pressed = set()
        self.mode = "zero"
        self.tokens = {"10.0.0.2": "TOKMETER", "10.0.0.3": "TOKBAT"}

    def request(self, method, url, json=None, headers=None, ssl=None, timeout=None, params=None):
        host = url.split("//", 1)[1].split("/", 1)[0]
        path = "/" + url.split("//", 1)[1].split("/", 1)[1]
        self.asked.append((method, host, path, json, headers))
        if path in self.fail:
            return self.fail[path]
        if path == "/api/user":
            return Resp(200, {"token": self.tokens[host]}) if host in self.pressed else Resp(403, {"error": "user:creation-not-enabled"})
        if headers.get("Authorization") != f"Bearer {self.tokens[host]}":
            return Resp(401, {"error": "user:unauthorized"})
        if path == "/api/batteries" and host == "10.0.0.2":
            if method == "PUT":
                self.mode = json["mode"]
            return Resp(200, {"mode": self.mode, "power_w": -300, "target_power_w": -300, "max_consumption_w": 800,
                              "max_production_w": 800, "battery_count": 2})
        if path == "/api/measurement" and host == "10.0.0.3":
            return Resp(200, {"state_of_charge_pct": 73, "power_w": -150, "cycles": 12, "energy_import_kwh": 50.5,
                              "energy_export_kwh": 40.25})
        return Resp(404, None)


def test_homewizard_battery_pairs_reads_and_steers():
    hw, kept = FakeHw(), {}
    d = HomeWizardBatteryDriver(cfg("homewizard_battery", {"host": "10.0.0.2", "battery_host": "10.0.0.3"},
                                    frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD})), hw, kept.get, kept.__setitem__)
    with pytest.raises(Exception, match="press the button on the P1 meter"):
        run(d.probe())
    hw.pressed.add("10.0.0.2")
    a = run(d.read())
    assert not a.online and "battery" in d.last_error
    hw.pressed.add("10.0.0.3")
    a = run(d.read())
    assert kept == {"10.0.0.2": "TOKMETER", "10.0.0.3": "TOKBAT"}
    assert a.online and a.soc == 73 and a.power_w == -300 and a.mode is Mode.AUTO
    assert a.own_kwh is None                         # one battery's counters are not the group of two's (#700)
    hw.fail["/api/batteries"] = Resp(200, {"mode": "zero", "power_w": -150, "battery_count": 1})
    assert run(d.read()).own_kwh == (50.5, 40.25)
    del hw.fail["/api/batteries"]
    run(d.apply(Desired(Mode.CHARGE)))
    assert hw.mode == "to_full" and run(d.read()).mode is Mode.CHARGE
    run(d.apply(Desired(Mode.HOLD)))
    assert hw.mode == "standby"
    with pytest.raises(ValueError):
        run(d.apply(Desired(Mode.DISCHARGE, 100)))
    p = run(d.probe())
    assert p["capacity_wh"] == 5400 and p["max_charge_w"] == 800 and p["soc"] == 73
    run(d.close())
    hw.tokens["10.0.0.2"] = "NEW"                    # the meter forgot HomePower's token: asked for again from the kept ones
    assert not run(d.read()).online and d._meter is None and kept["10.0.0.2"] == ""     # (#483: the refused token forgotten)
    hw.fail["/api/batteries"] = Resp(200, {"nothing": 1})
    kept["10.0.0.2"] = "NEW"
    assert not run(d.read()).online and "no Plug-In Batteries" in d.last_error


class FakeHw22(FakeHw):
    """A group with permissions (API 2.2 on), as HomeWizard documents them: standby empties them, zero with none is standby."""
    def __init__(self, mode="zero", permissions=("charge_allowed", "discharge_allowed")):
        super().__init__()
        self.mode, self.perm = mode, list(permissions)

    def request(self, method, url, json=None, **kw):
        if url.endswith("/api/batteries"):
            self.asked.append((method, json))
            if method == "PUT":
                self.mode = json["mode"]
                self.perm = json.get("permissions", [] if self.mode in ("standby", "to_full") else self.perm)
                if self.mode == "zero" and not self.perm:
                    self.mode = "standby"
            return Resp(200, {"mode": self.mode, "permissions": self.perm, "power_w": 0, "battery_count": 1})
        return super().request(method, url, json=json, **kw)


@pytest.mark.parametrize("level", [99, None])
@pytest.mark.parametrize("falls_to", ["zero", "before"])
def test_homewizard_battery_that_is_full(monkeypatch, level, falls_to):
    """#1210: to_full ends by itself. Told to charge still, the group is kept on standby (not told again and again, nor left to
    run the house), and what it fell to is not the user's choice."""
    from hp.drivers import homewizard_battery
    clock = [100.0]
    monkeypatch.setattr(homewizard_battery.time, "monotonic", lambda: clock[0])
    conf = cfg("homewizard_battery", {"host": "10.0.0.2", **({"battery_host": "10.0.0.3"} if level else {})},
               frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}))
    hw, saved = FakeHw22("predictive", BOTH), [None]
    d = HomeWizardBatteryDriver(conf, hw, hw.tokens.get, on_orig=saved.append)

    def at(soc):
        if level:
            hw.fail["/api/measurement"] = Resp(200, {"state_of_charge_pct": soc})
    fell = "zero" if falls_to == "zero" else "standby"
    at(60)
    run(d.apply(Desired(Mode.HOLD)))
    run(d.read())
    real = d._meter._call

    async def refused(method, path, body=None):
        if method == "PUT":
            raise RuntimeError("refused")
        return await real(method, path, body)
    d._meter._call = refused
    with pytest.raises(RuntimeError):
        run(d.apply(Desired(Mode.CHARGE)))
    d._meter._call = real
    run(d.apply(Desired(Mode.CHARGE)))                        # (one that failed is not one that has ended)
    assert hw.mode == "to_full" and run(d.read()).mode is Mode.CHARGE
    hw.mode, hw.perm = fell, list(BOTH) if fell == "zero" else []           # full
    at(level)
    a = run(d.read())
    assert a.mode is not Mode.CHARGE and a.not_charging is None
    for _ in range(2):
        run(d.apply(Desired(Mode.CHARGE)))
        assert hw.mode == "standby" and run(d.read()).mode is Mode.CHARGE          # resting: nothing more is sent
        assert run(d.read()).not_charging == "It is full."                 # (so it is not taken for a command that had no effect)
        d = HomeWizardBatteryDriver(conf, hw, hw.tokens.get, orig=saved[-1], on_orig=saved.append)      # (and over a restart)
        run(d.read())
    run(d.apply(Desired(Mode.CHARGE)))
    clock[0] += 4000                                          # its level has gone down, or may have
    at(90)
    assert run(d.read()).mode is Mode.HOLD
    run(d.apply(Desired(Mode.CHARGE)))
    assert hw.mode == "to_full"
    hw.mode = fell
    at(level)
    run(d.read())
    run(d.apply(Desired(Mode.HOLD)))
    assert hw.mode == "standby" and run(d.read()).mode is Mode.HOLD
    run(d.apply(Desired(Mode.AUTO)))
    assert hw.mode == "predictive" and saved[-1] is None


def test_homewizard_battery_goes_back_to_its_own_mode():
    """#759: Auto puts back the group's own mode and permissions; zero alone after standby would stay in standby."""
    modes = frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD})
    conf = cfg("homewizard_battery", {"host": "10.0.0.2"}, modes)
    for mode, perm in (("zero", BOTH), ("zero", ["charge_allowed"]), ("predictive", BOTH)):
        hw, saved = FakeHw22(mode, perm), []
        d = HomeWizardBatteryDriver(conf, hw, hw.tokens.get, on_orig=saved.append)
        assert run(d.read()).mode is Mode.AUTO
        run(d.apply(Desired(Mode.AUTO)))
        assert not [a for a in hw.asked if a[0] == "PUT"]            # already its own: left alone
        run(d.apply(Desired(Mode.HOLD)))
        assert saved == [{"mode": mode, "permissions": perm}] and hw.mode == "standby"
        d = HomeWizardBatteryDriver(conf, hw, hw.tokens.get, orig=saved[0], on_orig=saved.append)      # (restarted while held)
        run(d.apply(Desired(Mode.CHARGE)))
        run(d.apply(Desired(Mode.AUTO)))
        assert hw.mode == mode and saved[-1] is None and (mode != "zero" or hw.perm == perm)
    # another mode chosen in its app while HomePower held it: that one goes back, or stays (#1195)
    for again in (True, False):
        hw = FakeHw22("zero", BOTH)
        d = HomeWizardBatteryDriver(conf, hw, hw.tokens.get)
        run(d.apply(Desired(Mode.HOLD)))
        hw.mode, hw.perm = "predictive", list(BOTH)
        if again:
            run(d.apply(Desired(Mode.CHARGE)))
            assert hw.mode == "to_full"
        run(d.apply(Desired(Mode.AUTO)))
        assert hw.mode == "predictive" and d.orig is None
    hw = FakeHw22("standby", [])
    d = HomeWizardBatteryDriver(conf, hw, hw.tokens.get)
    run(d.apply(Desired(Mode.AUTO)))                                 # nothing known of what it had
    assert hw.mode == "zero" and hw.perm == BOTH


def test_homewizard_battery_without_a_battery_address_or_counters():
    hw = FakeHw()
    hw.fail["/api/batteries"] = Resp(200, {"mode": "odd", "power_w": None, "battery_count": None, "max_consumption_w": 0})
    d = HomeWizardBatteryDriver(cfg("homewizard_battery", {"host": "10.0.0.2"}), hw, lambda h: hw.tokens[h])
    a = run(d.read())
    assert a.online and a.soc is None and a.mode is None and a.own_kwh is None
    p = run(d.probe())
    assert p["capacity_wh"] == 2700 and p["max_charge_w"] is None
    d2 = HomeWizardBatteryDriver(cfg("homewizard_battery", {"host": "10.0.0.2", "battery_host": "10.0.0.3"}), hw,
                                 lambda h: hw.tokens[h])
    hw.fail["/api/measurement"] = Resp(200, [])
    assert run(d2.read()).soc is None
    d3 = HomeWizardBatteryDriver(cfg("homewizard_battery", {"host": "10.0.0.2"}), hw)       # no token store at all
    hw.pressed.add("10.0.0.2")
    assert run(d3.read()).online


def test_homewizard_refused_token_pairs_again():
    """#483: a token the device refused is not used again: the next connection after the button press pairs anew."""
    hw = FakeHw()
    kept = {"10.0.0.2": "STALE", "10.0.0.3": "TOKBAT"}
    store = {}

    def keep(host, token):
        store[host] = token                               # (what the manager is told; it keeps the old value here)
    d = HomeWizardBatteryDriver(cfg("homewizard_battery", {"host": "10.0.0.2", "battery_host": "10.0.0.3"}), hw, kept.get, keep)
    with pytest.raises(Exception, match="pair it again"):
        run(d.probe())
    assert store == {"10.0.0.2": ""}                      # only the meter's refused token forgotten
    with pytest.raises(Exception, match="press the button on the P1 meter"):
        run(d.probe())                                    # the kept STALE copy is not tried again
    hw.pressed.add("10.0.0.2")
    assert run(d.read()).online and store["10.0.0.2"] == "TOKMETER"
    d2 = HomeWizardBatteryDriver(cfg("homewizard_battery", {"host": "10.0.0.2"}), hw, {"10.0.0.2": "STALE"}.get)
    assert not run(d2.read()).online                      # (no token store to tell)
    hw.fail["/api/batteries"] = Resp(500, None)
    with pytest.raises(Exception):
        run(d.probe())                                    # any other failure: nothing forgotten
    assert store["10.0.0.2"] == "TOKMETER"


# ---------------------------------------------------------------- Hoymiles
class FakeMqtt:
    def __init__(self):
        self.subs, self.published, self.fail = {}, [], False

    async def async_subscribe(self, hass, topic, cb, qos=0):
        if self.fail:
            raise RuntimeError("MQTT is not set up")
        self.subs[topic] = cb

        def unsub():
            if topic == "boom":
                raise RuntimeError
            self.subs.pop(topic, None)
        return unsub

    async def async_publish(self, hass, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload))

    def send(self, obj, payload):
        self.subs[f"homeassistant/sensor/hm1/{obj}/state"](NS(payload=payload))


def hoymiles(mqtt):
    return HoymilesDriver(cfg("hoymiles", {"device_id": "hm1"}), object(), mqtt)


def test_hoymiles(monkeypatch):
    m = FakeMqtt()
    d = hoymiles(m)
    a = run(d.read())
    assert not a.online and "S-Miles" in d.last_error and len(m.subs) == 3
    m.send("quick", json.dumps({"soc": 64, "bat_p": -400, "grid_on_p": 380, "pv_p": 0, "flag": True}))
    m.send("device", json.dumps({"bat_temp": 21.5}))
    m.send("system", "not json")
    m.send("system", json.dumps(["x"]))
    a = run(d.read())
    assert a.online and a.soc == 64 and a.power_w == 400 and a.ac_w == 380 and a.temp_c == 21.5 and a.mode is None
    m.send("system", json.dumps({"ems_mode": "general"}))
    assert run(d.read()).mode is Mode.AUTO and d.behind(Desired(Mode.HOLD))      # (not sent since the start, #1207)
    run(d.apply(Desired(Mode.CHARGE, 5000)))
    assert m.published[-2:] == [("homeassistant/select/hm1/ems_mode/command", "mqtt_ctrl"),
                                ("homeassistant/number/hm1/power_ctrl/set", "-2000")]
    m.send("system", json.dumps({"ems_mode": "mqtt_ctrl"}))
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2000 and d.behind(Desired(Mode.CHARGE)) is None
    n = len(m.published)
    d._sent_at -= 31
    run(d.read())
    assert len(m.published) == n                             # reading never writes (#492)
    run(d.renew())
    assert len(m.published) == n + 2                         # the set point again, as the battery wants
    run(d.renew())
    assert len(m.published) == n + 2                         # (not due again yet)
    run(d.apply(Desired(Mode.DISCHARGE, 600)))
    assert m.published[-1][1] == "600"
    run(d.apply(Desired(Mode.HOLD)))
    assert m.published[-1][1] == "0" and run(d.read()).set_power_w == 0
    run(d.apply(Desired(Mode.AUTO)))
    assert m.published[-1] == ("homeassistant/select/hm1/ems_mode/command", "general")
    assert run(d.read()).mode is Mode.HOLD                   # mqtt_ctrl still reported, nothing held: 0 W
    d._heard = time.monotonic() - 999
    assert not run(d.read()).online
    with pytest.raises(ValueError):
        run(HoymilesDriver(cfg("hoymiles", {"device_id": "x"}, frozenset({Mode.AUTO})), None, m).apply(Desired(Mode.CHARGE)))


def test_hoymiles_retained_copy_is_not_hearing_from_it():
    # #1010: its figures are kept, but it is online only once it sends something itself
    m = FakeMqtt()
    d = hoymiles(m)
    run(d.read())
    m.subs["homeassistant/sensor/hm1/system/state"](NS(payload=json.dumps({"ems_mode": "general"}), retain=True))
    m.subs["homeassistant/sensor/hm1/quick/state"](NS(payload=json.dumps({"sys_soc": 64}), retain=True))
    assert not run(d.read()).online
    m.subs["homeassistant/sensor/hm1/quick/state"](NS(payload=json.dumps({"sys_soc": 60}), retain=False))
    a = run(d.read())
    assert a.online and a.soc == 60 and a.mode is Mode.AUTO


def test_hoymiles_failed_command_is_not_renewed():
    """#491: a command that fails to go out leaves nothing held to renew."""
    m = FakeMqtt()
    d = hoymiles(m)
    run(d.apply(Desired(Mode.CHARGE, 500)))

    async def refuse(*a, **kw):
        raise RuntimeError("broker gone")
    m.async_publish = refuse
    with pytest.raises(RuntimeError):
        run(d.apply(Desired(Mode.AUTO)))
    assert d._held is None


def test_hoymiles_probe_and_failures(monkeypatch):
    monkeypatch.setattr(hoy, "PROBE_WAIT_S", 0.3)
    m = FakeMqtt()
    d = hoymiles(m)
    with pytest.raises(HoymilesError, match="device id"):
        run(d.probe())
    m.send("quick", json.dumps({"sys_soc": 50, "sys_bat_p": 100, "sys_plug_p": -100, "sys_pv_p": 300}))
    p = run(d.probe())
    assert p["soc"] == 50 and p["serial"] == "hm1"
    run(d.close())
    assert m.subs == {}
    m.fail = True
    d2 = hoymiles(m)
    assert not run(d2.read()).online and "MQTT" in d2.last_error
    d2._unsub = [lambda: (_ for _ in ()).throw(RuntimeError())]
    run(d2.close())                                          # a failing unsubscribe is only logged
    assert d2._unsub == []
    assert hoy._loop_callback(lambda: None)._hass_callback is True


def test_hoymiles_uses_home_assistants_mqtt(monkeypatch):
    import sys
    import types
    comp = types.ModuleType("homeassistant.components")
    fake = types.ModuleType("homeassistant.components.mqtt")
    comp.mqtt = fake
    monkeypatch.setitem(sys.modules, "homeassistant.components", comp)
    monkeypatch.setitem(sys.modules, "homeassistant.components.mqtt", fake)
    assert HoymilesDriver(cfg("hoymiles", {"device_id": "x"}), None)._api() is fake


# ---------------------------------------------------------------- Powerwall
class FakeHass:
    def __init__(self, states):
        self.st = states
        self.calls = []
        self.states = NS(get=lambda e: self.st.get(e))
        self.services = NS(async_call=self._call)

    async def _call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, data))
        eid = data["entity_id"]
        if service == "set_value":
            self.st[eid] = NS(state=str(data["value"]), attributes=getattr(self.st.get(eid), "attributes", {}))
        elif service == "select_option":
            self.st[eid] = NS(state=data["option"], attributes={})
        else:
            self.st[eid] = NS(state="on" if service == "turn_on" else "off", attributes={})


PW_ENT = {"soc": "sensor.pw_charge", "power": "sensor.pw_power", "reserve": "number.pw_reserve", "mode": "select.pw_mode",
          "grid_charge": "switch.pw_grid", "grid": "sensor.pw_grid", "solar": "sensor.pw_solar"}


def pw_states():
    return {"sensor.pw_charge": NS(state="61.4", attributes={}), "sensor.pw_power": NS(state="1.5", attributes={"unit_of_measurement": "kW"}),
            "number.pw_reserve": NS(state="20", attributes={}), "select.pw_mode": NS(state="autonomous", attributes={}),
            "switch.pw_grid": NS(state="off", attributes={}), "sensor.pw_grid": NS(state="300", attributes={}),
            "sensor.pw_solar": NS(state="unavailable", attributes={})}


def test_powerwall():
    hass, saved = FakeHass(pw_states()), []
    d = PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), extra={"entities": PW_ENT}),
                        hass, on_orig=saved.append)
    a = run(d.read())
    assert a.soc == 61.4 and a.power_w == -1500 and a.grid_w == 300 and a.pv_w is None and a.mode is Mode.AUTO
    assert a.reserve_soc is None and d.last_quota["reserve"] == 20        # (on the sheet, not compared: #489)
    run(d.apply(Desired(Mode.HOLD)))
    assert saved[-1] == {"reserve": 20, "mode": "autonomous", "grid_charge": "off", "held": "hold", "wrote": saved[-1]["wrote"]}
    assert hass.calls[-2:] == [("select", "select_option", {"entity_id": "select.pw_mode", "option": "self_consumption"}),
                               ("number", "set_value", {"entity_id": "number.pw_reserve", "value": 62})]
    assert run(d.read()).mode is Mode.HOLD
    from core.reconcile import diff
    assert diff(Desired(Mode.HOLD, reserve_soc=20), run(d.read())) == []    # #489: a plan's floor is not re-sent every cooldown
    run(d.apply(Desired(Mode.CHARGE, target_soc=90)))
    assert ("switch", "turn_on", {"entity_id": "switch.pw_grid"}) in hass.calls and hass.st["number.pw_reserve"].state == "100"
    assert saved[-1]["reserve"] == 20 and saved[-1]["stop"] == 90                     # the user's own, not HomePower's
    run(d.apply(Desired(Mode.AUTO)))
    assert float(hass.st["number.pw_reserve"].state) == 20 and hass.st["select.pw_mode"].state == "autonomous"
    assert hass.st["switch.pw_grid"].state == "off" and saved[-1] is None
    run(d.apply(Desired(Mode.AUTO)))                      # nothing kept: nothing sent
    with pytest.raises(ValueError):
        run(d.apply(Desired(Mode.DISCHARGE, 100)))
    p = run(d.probe())
    assert p["model"] == "Tesla Powerwall" and p["soc"] == 61.4
    run(d.close())
    hass.st["sensor.pw_charge"] = NS(state="unknown", attributes={})
    assert not run(d.read()).online
    with pytest.raises(PowerwallError):
        run(d.probe())
    hass.st["sensor.pw_charge"] = NS(state="140", attributes={})
    hass.st["sensor.pw_power"] = NS(state="nan", attributes={})
    a = run(d.read())
    assert a.soc is None and a.power_w is None
    run(d.apply(Desired(Mode.HOLD)))                      # no charge level: the reserve stays as it was
    assert float(hass.st["number.pw_reserve"].state) == 20


def test_a_battery_whose_entities_are_unavailable_is_not_taken_as_handed_back():
    """Home Assistant takes a command for an unavailable entity without an error and does nothing (#829)."""
    from hp.drivers.zendure_ha import ZendureHaError
    hass, saved = FakeHass(pw_states()), []
    d = PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), extra={"entities": PW_ENT}),
                        hass, on_orig=saved.append)
    run(d.apply(Desired(Mode.HOLD)))
    there, sent = dict(hass.st), len(hass.calls)
    hass.st = {e: NS(state="unavailable", attributes={}) for e in there}
    with pytest.raises(PowerwallError, match="not handed back"):
        run(d.apply(Desired(Mode.AUTO)))
    assert len(hass.calls) == sent and saved[-1]["reserve"] == 20                # the user's own reserve is still known
    hass.st = there
    run(d.apply(Desired(Mode.AUTO)))
    assert float(hass.st["number.pw_reserve"].state) == 20 and saved[-1] is None

    hass, saved = FakeHass(zh_states()), []
    z = zendure_ha(hass, saved)
    run(z.apply(Desired(Mode.CHARGE, 300)))
    hass.st, sent = {e: NS(state="unavailable", attributes={}) for e in hass.st}, len(hass.calls)
    with pytest.raises(ZendureHaError, match="not handed back"):
        run(z.apply(Desired(Mode.AUTO)))
    assert len(hass.calls) == sent and saved[-1] is not None


def test_powerwall_with_only_the_required_entities():
    hass = FakeHass(pw_states())
    ent = {k: PW_ENT[k] for k in ("soc", "power", "reserve")}
    d = PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), extra={"entities": ent}), hass)

    def boom(v):
        raise RuntimeError("disk")
    d._on_orig = boom
    run(d.apply(Desired(Mode.CHARGE)))
    assert hass.calls == [("number", "set_value", {"entity_id": "number.pw_reserve", "value": 100})]
    run(d.apply(Desired(Mode.AUTO)))
    assert hass.calls[-1] == ("number", "set_value", {"entity_id": "number.pw_reserve", "value": 20})


# ---------------------------------------------------------------- entity strategies
CAPS = Capabilities(5000, 2000, 4000, 10, supported_modes=ALL)


def test_anker_solix_strategy():
    extra = {"strategy": "anker_solix", "entities": {"soc": "sensor.s", "power": "sensor.p", "mode": "select.m", "set_power": "number.o"},
             "mode_map": {"auto": "smartmeter", "discharge": "manual", "hold": "manual"}}
    caps = Capabilities(5000, 0, 800, 10, supported_modes=frozenset({Mode.AUTO, Mode.DISCHARGE, Mode.HOLD}))
    assert strategies.plan(extra, caps, Desired(Mode.HOLD)) == [
        ("number", "set_value", {"entity_id": "number.o", "value": 0}), ("select", "select_option", {"entity_id": "select.m", "option": "manual"})]
    assert strategies.plan(extra, caps, Desired(Mode.DISCHARGE, 1200))[0][2]["value"] == 800
    a = strategies.interpret(extra, caps, {"soc": "50", "power": "-100", "mode": "manual", "set_power": "300"})
    assert a.mode is Mode.DISCHARGE and a.set_power_w == 300          # the same option for both: 0 W is the Hold (#562)
    a = strategies.interpret(extra, caps, {"soc": "50", "power": "0", "mode": "manual", "set_power": "0"})
    assert a.mode is Mode.HOLD and a.maybe == ()
    a = strategies.interpret(extra, caps, {"soc": "50", "power": "0", "mode": "manual", "set_power": "unknown"})
    assert a.mode is None and a.maybe == (Mode.DISCHARGE, Mode.HOLD)


def test_goodwe_strategy():
    extra = {"strategy": "goodwe", "entities": {"soc": "sensor.s", "power": "sensor.p", "mode": "select.m", "set_power": "number.e",
                                                "target_soc": "number.t"},
             "mode_map": {"auto": "general", "charge": "eco_charge", "discharge": "eco_discharge", "hold": "eco_discharge"}}
    assert strategies.plan(extra, CAPS, Desired(Mode.CHARGE, 3000, target_soc=90)) == [
        ("number", "set_value", {"entity_id": "number.t", "value": 90}), ("number", "set_value", {"entity_id": "number.e", "value": 50}),
        ("select", "select_option", {"entity_id": "select.m", "option": "eco_charge"})]
    assert strategies.plan(extra, CAPS, Desired(Mode.HOLD))[0][2]["value"] == 0
    assert strategies.plan(extra, CAPS, Desired(Mode.AUTO)) == [("select", "select_option", {"entity_id": "select.m", "option": "general"})]
    assert strategies.plan(extra, CAPS, Desired(Mode.DISCHARGE)) == [("select", "select_option", {"entity_id": "select.m", "option": "eco_discharge"})]
    a = strategies.interpret(extra, CAPS, {"soc": "50", "power": "100", "mode": "general", "set_power": "25"})
    assert a.mode is Mode.AUTO and a.set_power_w == 1000
    assert strategies.interpret(extra, CAPS, {"mode": "general", "set_power": None}).set_power_w is None
    assert not strategies.interpret(extra, CAPS, {"mode": "unavailable", "set_power": "20"}).online


def test_goodwe_small_power_reads_back_as_the_same():
    """#490: the eco mode power is a whole percent of the inverter's: a small power reads back up to half a step off, and
    that is the setpoint asked for, not one to send again every cooldown."""
    from core.reconcile import diff
    extra = {"strategy": "goodwe", "entities": {"mode": "select.m", "set_power": "number.e"},
             "mode_map": {"auto": "general", "charge": "eco_charge", "discharge": "eco_discharge", "hold": "eco_discharge"}}
    caps = Capabilities(10000, 10000, 10000, 10)
    want = Desired(Mode.DISCHARGE, 350)
    sent = [c for c in strategies.plan(extra, caps, want) if c[2]["entity_id"] == "number.e"][0][2]["value"]
    a = strategies.interpret(extra, caps, {"mode": "eco_discharge", "set_power": str(sent)})
    assert sent == 4 and a.set_power_w == 400 and a.set_power_step_w == 100 and diff(want, a) == []
    assert [d.field for d in diff(Desired(Mode.DISCHARGE, 600), a)] == ["power_w"]    # (a real change still differs)


def test_powerwall_settings_changed_elsewhere_are_set_again(monkeypatch):
    """#1194: held by its reserve and mode; a change in the Tesla app left it shown as held, doing something else."""
    from hp.drivers import powerwall
    clock = [50.0]
    monkeypatch.setattr(powerwall.time, "monotonic", lambda: clock[0])
    modes, saved = frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), []
    hass = FakeHass(pw_states())
    d = PowerwallDriver(cfg("tesla_powerwall", modes=modes, extra={"entities": PW_ENT}), hass, on_orig=saved.append)
    assert d.behind(Desired(Mode.CHARGE, target_soc=80)) is None
    run(d.apply(Desired(Mode.CHARGE, target_soc=90)))
    assert d.behind(Desired(Mode.CHARGE, target_soc=90)) is None and d.behind(Desired(Mode.HOLD)) is None
    assert d.behind(Desired(Mode.CHARGE)) and d.behind(Desired(Mode.CHARGE, target_soc=80)) == "to stop at 80% (now 90%)"      # (#1208)
    assert d.behind(Desired(Mode.CHARGE, target_soc=91), 60) is None and d.behind(Desired(Mode.CHARGE, target_soc=91), 90)
    run(d.apply(Desired(Mode.CHARGE, target_soc=80)))
    n = len(hass.calls)
    clock[0] += 300
    hass.st["number.pw_reserve"] = NS(state="20", attributes={})
    run(d.renew())
    assert len(hass.calls) == n                                           # Tesla's cloud may still show the old one
    clock[0] += 300
    run(d.renew())
    assert hass.st["number.pw_reserve"].state == "80" and len(hass.calls) == n + 1
    hass.st["number.pw_reserve"] = NS(state="20", attributes={})
    run(d.renew())
    assert len(hass.calls) == n + 1                                       # not again at once
    # after a restart too, and its mode
    hass.st["number.pw_reserve"] = NS(state="80", attributes={})
    hass.st[PW_ENT["mode"]] = NS(state="autonomous", attributes={})
    d = PowerwallDriver(d.config, hass, orig=saved[-1])
    run(d.renew())
    assert hass.st[PW_ENT["mode"]].state == "self_consumption" and len(hass.calls) == n + 2
    clock[0] += 700
    hass.st["number.pw_reserve"] = NS(state="100", attributes={})         # raised, for a storm coming: left
    run(d.renew())
    assert len(hass.calls) == n + 2
    run(d.apply(Desired(Mode.AUTO)))
    clock[0] += 700
    hass.st["number.pw_reserve"] = NS(state="33", attributes={})
    n = len(hass.calls)
    run(d.renew())
    assert len(hass.calls) == n                                           # handed back: it is the user's


def test_powerwall_does_not_go_by_what_tesla_still_shows(monkeypatch):
    """#1201: its cloud shows the old settings for minutes: a Charge soon after a Hold saw the grid switch still on, and left it."""
    from hp.drivers import powerwall
    clock = [5.0]
    monkeypatch.setattr(powerwall.time, "monotonic", lambda: clock[0])
    hass = FakeHass(pw_states())
    d = PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), extra={"entities": PW_ENT}), hass)

    def sent(want):
        n = len(hass.calls)
        run(d.apply(want))
        hass.st["switch.pw_grid"] = NS(state="on", attributes={})      # as it was before, for a while yet
        return [c[1] for c in hass.calls[n:]]
    hass.st["switch.pw_grid"] = NS(state="on", attributes={})
    assert sent(Desired(Mode.HOLD)) == ["select_option", "turn_off", "set_value"]
    clock[0] += 60
    assert sent(Desired(Mode.CHARGE, target_soc=90)) == ["select_option", "turn_on", "set_value"]
    clock[0] += 400
    assert sent(Desired(Mode.CHARGE, target_soc=90)) == ["set_value"]         # (shown for long: as it is)
    hass.st["sensor.pw_charge"] = NS(state="90", attributes={})
    n = len(hass.calls)
    for wait, calls in ((10, 1), (10, 1), (100, 1), (100, 2)):               # stopped at the target: once, and again when it still shows on
        clock[0] += wait
        run(d.renew())
        hass.st["switch.pw_grid"] = NS(state="on", attributes={})
        assert len(hass.calls) == n + calls
    clock[0] += 100
    d._put_at -= 1000
    assert "turn_on" in sent(Desired(Mode.CHARGE, target_soc=100))


def test_powerwall_holds_what_the_sun_adds(monkeypatch):
    """#1200"""
    from hp.drivers import powerwall
    clock = [50.0]
    monkeypatch.setattr(powerwall.time, "monotonic", lambda: clock[0])
    hass = FakeHass({**pw_states(), "sensor.pw_charge": NS(state="50", attributes={})})
    d = PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), extra={"entities": PW_ENT}), hass)
    hass.st[PW_ENT["power"]] = NS(state="-1.5", attributes={"unit_of_measurement": "kW"})
    run(d.apply(Desired(Mode.HOLD)))
    for level, wait, want in ((52.9, 400, "50"), (54, 10, "54"), (58, 10, "54"), (58, 400, "58"), (56, 400, "58"), (82, 400, "100"), (97, 400, "100")):
        clock[0] += wait
        hass.st["sensor.pw_charge"] = NS(state=str(level), attributes={})
        run(d.renew())
        assert hass.st["number.pw_reserve"].state == want, (level, wait)
    run(d.apply(Desired(Mode.AUTO)))
    assert float(hass.st["number.pw_reserve"].state) == 20
    clock[0] += 400
    hass.st["sensor.pw_charge"] = NS(state="50", attributes={})
    run(d.apply(Desired(Mode.HOLD)))
    for level, w, want in ((51.4, "0.05", "50"), (50.8, "0.4", "50"), (51.4, "0.4", "52")):    # a cloud: it gives back what came
        clock[0] += 400
        hass.st["sensor.pw_charge"] = NS(state=str(level), attributes={})
        hass.st[PW_ENT["power"]] = NS(state=w, attributes={"unit_of_measurement": "kW"})
        run(d.renew())
        assert hass.st["number.pw_reserve"].state == want, (level, w)
    hass.st["number.pw_reserve"] = NS(state="80", attributes={})          # raised in the Tesla app: not lowered to what the sun adds
    hass.st["sensor.pw_charge"] = NS(state="60", attributes={})
    clock[0] += 400
    run(d.renew())
    assert hass.st["number.pw_reserve"].state == "80"


def test_powerwall_reserve_is_never_between_80_and_100():
    """#752: Tesla resets a backup reserve of 81-99 % to 80 %."""
    modes = frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD})
    hass = FakeHass({**pw_states(), "sensor.pw_charge": NS(state="91.3", attributes={})})
    d = PowerwallDriver(cfg("tesla_powerwall", modes=modes, extra={"entities": PW_ENT}), hass)
    run(d.renew())                                                        # nothing held: nothing sent
    assert hass.calls == []
    run(d.apply(Desired(Mode.HOLD)))
    assert hass.st["number.pw_reserve"].state == "100" and hass.st["switch.pw_grid"].state == "off"
    run(d.apply(Desired(Mode.CHARGE, target_soc=95)))
    run(d.renew())                                                        # not there yet
    assert hass.st["number.pw_reserve"].state == "100" and hass.st["switch.pw_grid"].state == "on"
    hass.st["sensor.pw_charge"] = NS(state="95", attributes={})
    run(d.renew())
    assert hass.st["switch.pw_grid"].state == "off" and run(d.read()).mode is Mode.CHARGE
    n = len(hass.calls)
    run(d.renew())
    assert len(hass.calls) == n                                           # said once
    run(d.apply(Desired(Mode.CHARGE, target_soc=80)))
    assert hass.st["number.pw_reserve"].state == "80" and "stop" not in d.orig
    run(d.apply(Desired(Mode.AUTO)))
    assert float(hass.st["number.pw_reserve"].state) == 20
    # no grid-charging switch to keep a Hold off the grid: 80 %
    d = PowerwallDriver(cfg("tesla_powerwall", modes=modes, extra={"entities": {k: PW_ENT[k] for k in ("soc", "power", "reserve")}}), hass)
    run(d.apply(Desired(Mode.HOLD)))
    assert hass.st["number.pw_reserve"].state == "80"


def test_powerwall_hold_never_charges_from_the_grid():
    """#473: Hold switches grid charging off; Auto puts the user's own setting back."""
    st = pw_states()
    st["switch.pw_grid"] = NS(state="on", attributes={})
    hass = FakeHass(st)
    d = PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), extra={"entities": PW_ENT}), hass)
    run(d.apply(Desired(Mode.HOLD)))
    assert hass.st["switch.pw_grid"].state == "off"
    run(d.apply(Desired(Mode.AUTO)))
    assert hass.st["switch.pw_grid"].state == "on"


# ---------------------------------------------------------------- Zendure through Zendure-HA (#501)
ZH_ENT = {"soc": "sensor.hyper_electric_level", "charge": "sensor.hyper_output_pack_power", "discharge": "sensor.hyper_pack_input_power",
          "ac_mode": "select.hyper_ac_mode", "input_limit": "number.hyper_input_limit", "output_limit": "number.hyper_output_limit",
          "solar": "sensor.hyper_solar_input_power", "grid_in": "sensor.hyper_grid_input_power", "home_out": "sensor.hyper_output_home_power"}


def zh_states():
    return {"sensor.hyper_electric_level": NS(state="55", attributes={}), "sensor.hyper_output_pack_power": NS(state="0.4", attributes={"unit_of_measurement": "kW"}),
            "sensor.hyper_pack_input_power": NS(state="0", attributes={}), "select.hyper_ac_mode": NS(state="output", attributes={}),
            "number.hyper_input_limit": NS(state="0", attributes={"max": 1200}), "number.hyper_output_limit": NS(state="200", attributes={"max": 1200}),
            "sensor.hyper_solar_input_power": NS(state="600", attributes={}), "sensor.hyper_grid_input_power": NS(state="0", attributes={}),
            "sensor.hyper_output_home_power": NS(state="200", attributes={}),
            "select.zendure_manager_operation": NS(state="off", attributes={})}


def zendure_ha(hass, saved=None, **kw):
    from hp.drivers.zendure_ha import ZendureHaDriver
    d = ZendureHaDriver(cfg("zendure_ha", extra={"entities": ZH_ENT}, max_c=1200, max_d=1200), hass,
                        on_orig=saved.append if saved is not None else None, **kw)
    d._manager = "select.zendure_manager_operation"
    return d


def test_zendure_ha():
    from hp.drivers.zendure_ha import ZendureHaError
    hass, saved = FakeHass(zh_states()), []
    d = zendure_ha(hass, saved)
    a = run(d.read())
    assert a.soc == 55 and a.power_w == 400 and a.ac_w == 200 and a.pv_w == 600 and a.mode is Mode.AUTO and a.set_power_w is None
    assert d.last_quota["manager"] == "off" and d.last_quota["ac_mode"] == "output"
    p = run(d.probe())
    assert p["max_charge_w"] == 1200 and p["max_discharge_w"] == 1200 and p["soc"] == 55
    run(d.apply(Desired(Mode.CHARGE, 5000)))              # above its own maximum: the most it takes
    assert saved[-1] == {"ac_mode": "output", "input_limit": 0, "output_limit": 200}
    assert hass.calls[-2:] == [("number", "set_value", {"entity_id": "number.hyper_input_limit", "value": 1200}),
                               ("select", "select_option", {"entity_id": "select.hyper_ac_mode", "option": "input"})]
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == a.set_power_top_w == 1200
    from core.reconcile import diff
    assert diff(Desired(Mode.CHARGE, 5000), a) == []                                  # (#760) not sent again every cooldown
    run(d.apply(Desired(Mode.DISCHARGE, 700)))
    a = run(d.read())
    assert a.mode is Mode.DISCHARGE and a.set_power_w == 700
    run(d.apply(Desired(Mode.HOLD)))
    a = run(d.read())
    assert a.mode is Mode.HOLD and a.set_power_w == 0
    assert saved[-1]["output_limit"] == 200                # the user's own, not HomePower's
    # changed back behind HomePower's back: the next command says so
    run(d.apply(Desired(Mode.DISCHARGE, 500)))
    hass.st["number.hyper_output_limit"] = NS(state="0", attributes={})
    run(d.read())
    with pytest.raises(ZendureHaError, match="changed HomePower's setting back"):
        run(d.apply(Desired(Mode.DISCHARGE, 500)))
    # its own power manager on: refused, and said why
    hass.st["select.zendure_manager_operation"] = NS(state="smart", attributes={})
    with pytest.raises(ZendureHaError, match="Operation: smart"):
        run(d.apply(Desired(Mode.CHARGE, 500)))
    run(d.apply(Desired(Mode.AUTO)))                       # handing back is always allowed
    assert hass.st["select.hyper_ac_mode"].state == "output" and float(hass.st["number.hyper_output_limit"].state) == 200
    assert float(hass.st["number.hyper_input_limit"].state) == 0 and saved[-1] is None
    n = len(hass.calls)
    run(d.apply(Desired(Mode.AUTO)))                       # nothing kept: nothing sent
    assert len(hass.calls) == n
    with pytest.raises(ValueError):
        run(zendure_ha(hass).__class__(cfg("zendure_ha", modes=frozenset({Mode.AUTO}), extra={"entities": ZH_ENT}), hass).apply(Desired(Mode.HOLD)))
    run(d.close())
    hass.st["sensor.hyper_electric_level"] = NS(state="unavailable", attributes={})
    assert not run(d.read()).online and "battery level" in d.last_error
    with pytest.raises(ZendureHaError):
        run(d.probe())


def test_zendure_ha_after_a_restart_and_with_only_the_required_entities():
    hass = FakeHass(zh_states())
    ent = {k: v for k, v in ZH_ENT.items() if k not in ("solar", "grid_in", "home_out")}
    from hp.drivers.zendure_ha import ZendureHaDriver
    d = ZendureHaDriver(cfg("zendure_ha", extra={"entities": ent}), hass, orig={"ac_mode": "input", "input_limit": 300, "output_limit": 0})
    d._manager = "select.zendure_manager_operation"
    a = run(d.read())                                     # held when HomePower stopped: read as it is, so it is handed back
    assert a.mode is Mode.DISCHARGE and a.set_power_w == 200 and a.ac_w is None and a.pv_w is None
    hass.st["number.hyper_output_limit"] = NS(state="0", attributes={})
    assert run(d.read()).mode is Mode.HOLD
    hass.st["select.hyper_ac_mode"] = NS(state="input", attributes={})
    hass.st["number.hyper_input_limit"] = NS(state="0", attributes={"max": True})
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 0    # input at 0 W: a charge at 0 W (a Hub asked to charge), not re-sent
    assert run(d.probe())["max_charge_w"] is None          # (True is no maximum)

    def boom(v):
        raise RuntimeError("disk")
    d._on_orig = boom
    hass.st["sensor.hyper_pack_input_power"] = NS(state="unknown", attributes={})
    assert run(d.read()).power_w is None
    run(d.apply(Desired(Mode.AUTO)))                      # puts back what it had, even when saving fails
    assert hass.calls[-1] == ("select", "select_option", {"entity_id": "select.hyper_ac_mode", "option": "input"})
    assert ("number", "set_value", {"entity_id": "number.hyper_input_limit", "value": 300}) in hass.calls
    run(d.apply(Desired(Mode.DISCHARGE)))                 # no power asked: its most
    assert ("number", "set_value", {"entity_id": "number.hyper_output_limit", "value": 2000}) in hass.calls


def test_zendure_ha_2_is_read_but_not_steered(monkeypatch):
    """Zendure-HA 2 has no AC mode select: the battery is still read, a command says why it cannot be given, and the power
    manager is found under its new unique id (#932)."""
    pytest.importorskip("homeassistant.core")        # (or the stand-in test_coordinator_logic.py leaves)
    import sys
    import types
    from hp.drivers.zendure_ha import ZendureHaDriver, ZendureHaError
    er = types.ModuleType("homeassistant.helpers.entity_registry")
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.entity_registry", er)
    old = NS(entity_id="select.zendure_manager_operation", platform="zendure_ha", domain="select", unique_id="zendure_manager_operation")
    new = NS(entity_id="select.zendure_mode", platform="zendure_ha", domain="select", unique_id="Zendure_mode")
    reg = NS(entities={"m": old})
    er.async_get = lambda h: reg
    hass, saved = FakeHass(zh_states()), []
    d = ZendureHaDriver(cfg("zendure_ha", extra={"entities": ZH_ENT}, max_c=1200, max_d=1200), hass, on_orig=saved.append)
    run(d.apply(Desired(Mode.CHARGE, 500)))
    assert run(d.read()).mode is Mode.CHARGE and run(d.probe())["control"] is True
    # 1.x with the select gone (switched off by the user): not reading, as before
    mode = hass.st.pop("select.hyper_ac_mode")
    assert not run(d.read()).online
    hass.st["select.hyper_ac_mode"] = mode
    # the manager renamed while HomePower runs: found again at once, and its mode still refuses a command
    del hass.st["select.zendure_manager_operation"]
    reg.entities["m"] = NS(entity_id="select.my_manager", platform="zendure_ha", domain="select", unique_id="zendure_manager_operation")
    hass.st["select.my_manager"] = NS(state="smart", attributes={})
    with pytest.raises(ZendureHaError, match="Operation: smart"):
        run(d.apply(Desired(Mode.CHARGE, 500)))
    # upgraded to 2 while HomePower was charging it
    del hass.st["select.my_manager"], hass.st["select.hyper_ac_mode"]
    reg.entities["m"], hass.st["select.zendure_mode"] = new, NS(state="off", attributes={})
    a = run(d.read())
    assert a.online and a.soc == 55 and a.power_w == 400 and a.mode is Mode.AUTO and a.set_power_w is None
    assert run(d.probe())["control"] is False
    n = len(hass.calls)
    with pytest.raises(ZendureHaError, match="read this battery but not steer it"):
        run(d.apply(Desired(Mode.CHARGE, 500)))
    assert len(hass.calls) == n
    run(d.apply(Desired(Mode.AUTO)))                       # its own limits go back; there is no mode to put back
    assert [c[1] for c in hass.calls[n:]] == ["set_value", "set_value"] and saved[-1] is None
    hass.st["sensor.hyper_electric_level"] = NS(state="unavailable", attributes={})
    assert not run(d.read()).online


def test_zendure_ha_finds_its_power_manager(monkeypatch):
    """Zendure-HA's Operation select is found in the entity registry; without one (or the registry), nothing is checked."""
    pytest.importorskip("homeassistant.core")        # (or the stand-in test_coordinator_logic.py leaves)
    import sys
    import types
    er = types.ModuleType("homeassistant.helpers.entity_registry")
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.entity_registry", er)
    hass = FakeHass(zh_states())
    from hp.drivers.zendure_ha import ZendureHaDriver
    import hp.drivers.zendure_ha as zh
    monkeypatch.setattr(zh.time, "monotonic", lambda: 12.0)       # just booted: the first look still happens
    d = ZendureHaDriver(cfg("zendure_ha", extra={"entities": ZH_ENT}), hass)
    reg = NS(entities={"a": NS(entity_id="select.other", platform="zendure_ha", domain="select", unique_id="hyper_ac_mode"),
                       "b": NS(entity_id="select.zendure_manager_operation", platform="zendure_ha", domain="select",
                               unique_id="zendure_manager_operation")})
    er.async_get = lambda h: reg
    assert d._manager_eid() == "select.zendure_manager_operation"
    # switched off in Home Assistant (registered, no state): not searched for at every reading (#932)
    looks = []
    er.async_get = lambda h: looks.append(1) or reg
    del hass.st["select.zendure_manager_operation"]
    assert [d._manager_eid() for _ in range(5)] == ["select.zendure_manager_operation"] * 5 and len(looks) == 1
    er.async_get = lambda h: (_ for _ in ()).throw(RuntimeError("no registry"))
    d2 = ZendureHaDriver(cfg("zendure_ha", extra={"entities": ZH_ENT}), hass)
    assert d2._manager_eid() is None and d2._manager_mode() is None
    # not there: not searched for again at every reading, only after a while
    er.async_get = lambda h: reg
    assert d2._manager_eid() is None
    monkeypatch.setattr(zh.time, "monotonic", lambda: 313.0)
    assert d2._manager_eid() == "select.zendure_manager_operation"


@pytest.mark.parametrize("seed", range(8))
def test_whatever_has_no_value_for_a_while_its_own_settings_come_back(seed):
    """#1143: Home Assistant takes a command for an unavailable entity without an error and does nothing. An operation mode or a
    limit with no value as control was taken was never put back; one with none at the hand-back was forgotten."""
    import random

    class Flaky(FakeHass):
        async def _call(self, domain, service, data, blocking=False):
            if self.st[data["entity_id"]].state != "unavailable":
                await super()._call(domain, service, data, blocking)

    rnd = random.Random(seed)
    for make_one, states, own in (
            (lambda h, kept: PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), extra={"entities": PW_ENT}), h, on_orig=kept.append),
             pw_states, ("number.pw_reserve", "select.pw_mode", "switch.pw_grid")),
            (zendure_ha, zh_states, ("select.hyper_ac_mode", "number.hyper_input_limit", "number.hyper_output_limit"))):
        for _ in range(60):
            hass, saved = Flaky(states()), [None]
            before, d = {e: hass.st[e].state for e in own}, make_one(hass, saved)
            modes = [Mode.HOLD, Mode.CHARGE]
            for n in range(rnd.randint(2, 7)):
                gone = {e: hass.st[e] for e in own if rnd.random() < .3}
                for e in gone:
                    hass.st[e] = NS(state="unavailable", attributes={})
                try:
                    run(d.apply(Desired(Mode.AUTO if rnd.random() < .3 else rnd.choice(modes), 600, target_soc=80)))
                except Exception:  # noqa: BLE001 - refused: tried again by the control loop
                    pass
                hass.st.update({e: st for e, st in gone.items() if hass.st[e].state == "unavailable"})
            run(d.apply(Desired(Mode.AUTO)))
            now = {e: hass.st[e].state for e in own}
            assert {e: float(v) if v.replace(".", "").isdigit() else v for e, v in now.items()} == {
                e: float(v) if v.replace(".", "").isdigit() else v for e, v in before.items()} and saved[-1] is None


def test_powerwall_held_again_before_the_cloud_shows_the_hand_back(monkeypatch):
    """#1145 (as #1144): a poll just after the hand-back can still give HomePower's own raised reserve."""
    from hp.drivers import powerwall as P

    clock = [1000.0]
    monkeypatch.setattr(P, "time", NS(monotonic=lambda: clock[0]))
    hass, saved = FakeHass(pw_states()), []
    d = PowerwallDriver(cfg("tesla_powerwall", modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), extra={"entities": PW_ENT}), hass, on_orig=saved.append)
    run(d.apply(Desired(Mode.CHARGE, target_soc=70)))
    raised = {e: hass.st[e] for e in ("number.pw_reserve", "select.pw_mode", "switch.pw_grid")}
    own = {"reserve": 20, "mode": "autonomous", "grid_charge": "off"}
    for later, reads, want in ((10, raised, 20), (10, {**raised, "number.pw_reserve": NS(state="35", attributes={})}, 35), (1000, raised, 70)):
        run(d.apply(Desired(Mode.AUTO)))
        clock[0] += later
        hass.st.update(reads)
        hass.calls.clear()
        run(d.apply(Desired(Mode.HOLD)))
        assert want != 20 or ("select", "select_option", {"entity_id": "select.pw_mode", "option": "self_consumption"}) in hass.calls
        assert d.orig["reserve"] == want and (want != 20 or {k: d.orig[k] for k in own} == own)
