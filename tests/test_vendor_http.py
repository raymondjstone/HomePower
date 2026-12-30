"""The vendor drivers on a battery's own local HTTP API (#453 Indevolt, #454 Zendure, #456 Sessy) and the shared base, against
fake web servers that answer as the vendors' documents describe."""
import asyncio
import json
from urllib.parse import parse_qs, unquote, urlsplit

import aiohttp
import pytest

from one_loop import run
from core.models import Capabilities, Desired, DeviceConfig, Mode
from hp.drivers.local_http import LocalApiError, LocalHttpDriver, num, pct
from hp.drivers.indevolt import IndevoltDriver
from hp.drivers.sessy import SessyDriver
from hp.drivers.zendure import ZendureDriver

ALL = frozenset(Mode)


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


class FakeServer:
    """An aiohttp session: request(method, url, ...) routed to handle(method, path, query, body)."""

    def __init__(self):
        self.asked, self.fail = [], {}

    def request(self, method, url, headers=None, timeout=None, json=None, params=None, ssl=None):
        parts = urlsplit(url)
        self.asked.append((method, parts.path, parts.query, json, headers))
        f = self.fail.get(parts.path)
        if isinstance(f, BaseException):
            raise f
        if f is not None:
            return f
        status, body = self.handle(method, parts.path, parts.query, json)
        return Resp(status, body)

    def handle(self, method, path, query, body):
        return 404, None


def cfg(driver, conn=None, modes=ALL, max_c=2400, max_d=2400, min_soc=10):
    return DeviceConfig("b", "Battery", driver, Capabilities(5000, max_c, max_d, min_soc, supported_modes=modes),
                        extra={"driver": driver, "connection": {"host": "10.0.0.9", **(conn or {})}})


# ---------------------------------------------------------------- the base
def test_base(monkeypatch):
    assert num(True) is None and num("x") is None and num("nan") is None and num("2.5") == 2.5 and pct(150) is None
    s = FakeServer()
    d = LocalHttpDriver(cfg("x", {"host": "fe80::1", "port": 81}), s)
    assert d.base == "http://[fe80::1]:81"
    for name in ("_read", "_probe"):
        with pytest.raises(NotImplementedError):
            run(getattr(d, name)())
    with pytest.raises(NotImplementedError):
        run(d._command(Desired(Mode.AUTO)))
    run(d.close())
    saved = []
    d._on_orig = saved.append
    d.remember({"a": 1})

    def boom(v):
        raise RuntimeError
    d._on_orig = boom
    d.remember(None)
    assert saved == [{"a": 1}] and d.orig is None
    assert d.watts(Desired(Mode.HOLD)) == 0 and d.watts(Desired(Mode.CHARGE)) == 2400
    s.fail["/a"] = Resp(401, {})
    with pytest.raises(LocalApiError, match="login"):
        run(d.request("GET", "/a"))
    s.fail["/a"] = Resp(500, {})
    with pytest.raises(LocalApiError, match="HTTP 500"):
        run(d.request("GET", "/a"))
    s.fail["/a"] = Resp(200, ValueError("not json"))
    assert run(d.request("GET", "/a", params={"x": 1})) is None
    with pytest.raises(LocalApiError, match="not the battery's API"):
        run(d.get_json("/a"))
    s.fail["/a"] = aiohttp.ClientError("down")
    with pytest.raises(LocalApiError, match="down"):
        run(d.request("GET", "/a"))
    s.fail["/a"] = asyncio.TimeoutError()
    with pytest.raises(LocalApiError, match="^/a: no answer in time$"):
        run(d.request("GET", "/a"))
    d.ssl = lambda: "ctx"
    s.fail["/a"] = Resp(200, {"ok": 1})
    assert run(d.get_json("/a")) == {"ok": 1}
    with pytest.raises(ValueError):
        run(LocalHttpDriver(cfg("x", modes=frozenset({Mode.AUTO})), s).apply(Desired(Mode.CHARGE)))


def test_spacing_between_requests(monkeypatch):
    slept = []

    async def fake_sleep(t):
        slept.append(t)
    import hp.drivers.local_http as lh
    monkeypatch.setattr(lh.asyncio, "sleep", fake_sleep)
    s = FakeServer()
    s.fail["/x"] = Resp(200, {})
    d = IndevoltDriver(cfg("indevolt"), s)
    run(d.request("GET", "/x"))
    run(d.request("GET", "/x"))
    assert slept and 0 < slept[0] <= 1.0


# ---------------------------------------------------------------- Zendure
class FakeZendure(FakeServer):
    def __init__(self):
        super().__init__()
        self.props = {"electricLevel": 64, "solarInputPower": 300, "outputPackPower": 250, "packInputPower": 0,
                      "gridInputPower": 0, "outputHomePower": 50, "acMode": 2, "inputLimit": 0, "outputLimit": 100,
                      "hyperTmp": 2981, "chargeMaxLimit": 2400, "inverseMaxPower": 2400, "minSoc": 100, "flag": True}
        self.hems = False

    def handle(self, method, path, query, body):
        if path == "/properties/report":
            if self.hems:
                self.props.update(acMode=2, outputLimit=0)        # its own loop changed it back
            return 200, {"sn": "ZEN123", "product": "SolarFlow 2400 AC", "properties": dict(self.props), "packData": []}
        if path == "/properties/write" and method == "POST":
            assert body["sn"] == "ZEN123"
            self.props.update(body["properties"])
            return 200, {}
        return 404, None


def test_zendure():
    z, saved = FakeZendure(), []
    d = ZendureDriver(cfg("zendure"), z, on_orig=saved.append)
    a = run(d.read())
    assert a.soc == 64 and a.power_w == 250 and a.ac_w == 50 and a.pv_w == 300 and a.temp_c == 25.0 and a.mode is Mode.AUTO
    assert a.packs == () and a.eps_w is None and not a.ac_port_apart
    assert a.set_power_w is None
    assert "flag" not in d.last_quota
    run(d.apply(Desired(Mode.CHARGE, 1200)))
    assert saved[-1] == {"acMode": 2, "inputLimit": 0, "outputLimit": 100}
    assert z.asked[-1][3] == {"sn": "ZEN123", "properties": {"acMode": 1, "inputLimit": 1200, "smartMode": 1}}
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 1200
    run(d.apply(Desired(Mode.DISCHARGE, 800)))
    assert run(d.read()).mode is Mode.DISCHARGE
    run(d.apply(Desired(Mode.HOLD)))
    a = run(d.read())
    assert a.mode is Mode.HOLD and a.set_power_w == 0
    run(d.apply(Desired(Mode.DISCHARGE, 800)))
    z.hems = True
    run(d.read())
    with pytest.raises(LocalApiError, match="HEMS"):
        run(d.apply(Desired(Mode.DISCHARGE, 800)))
    z.hems = False
    run(d.apply(Desired(Mode.AUTO)))
    assert z.asked[-1][3]["properties"] == {"acMode": 2, "inputLimit": 0, "outputLimit": 100, "smartMode": 0} and saved[-1] is None
    run(d.apply(Desired(Mode.AUTO)))                    # nothing remembered: nothing sent
    z.props.update(acMode=9, packInputPower=None, hyperTmp=None)
    a = run(d.read())
    assert a.mode is None and a.power_w is None and a.temp_c is None
    p = run(ZendureDriver(cfg("zendure"), z).probe())
    assert p["model"] == "Zendure SolarFlow 2400 AC" and p["serial"] == "ZEN123" and p["min_soc"] == 10 and p["power_w"] is None
    z.props.update(chargeMaxLimit=0, inverseMaxPower=None, minSoc=None, packInputPower=10)
    p = run(ZendureDriver(cfg("zendure"), z).probe())
    assert p["max_charge_w"] is None and p["min_soc"] is None and p["power_w"] == 240
    z.fail["/properties/report"] = Resp(200, {"sn": "x"})
    assert not run(d.read()).online
    with pytest.raises(LocalApiError, match="port 80"):
        run(d.probe())


def test_zendure_battery_packs():
    """#500: each pack in packData, for the packs table; the battery's temperature is its coldest pack's."""
    from core.models import Pack
    from hp.drivers.zendure import kelvin10, packs
    z = FakeZendure()
    report = z.handle

    def with_packs(method, path, query, body):
        code, data = report(method, path, query, body)
        if path == "/properties/report":
            data["packData"] = [
                {"sn": "AB2000X1", "socLevel": 70, "state": 1, "power": 300, "maxTemp": 2961, "totalVol": 4850, "softVersion": 4113,
                 "heatState": 0},
                "junk",
                {"sn": "", "socLevel": 66, "state": 2, "power": 250, "maxTemp": 2891, "totalVol": 51, "heatState": 1},
                {"socLevel": None, "state": None, "power": None, "maxTemp": 0, "totalVol": 0}]
        return code, data
    z.handle = with_packs
    a = run(ZendureDriver(cfg("zendure"), z).read())
    assert a.temp_c == 16.0 and len(a.packs) == 3
    assert a.packs[0] == Pack(n=1, serial="AB2000X1", software="4113", status="charging", voltage_v=48.5, power_w=300, soc=70, temp_max_c=23.0)
    assert a.packs[1] == Pack(n=3, status="heating", voltage_v=51, power_w=-250, soc=66, temp_max_c=16.0)
    assert a.packs[2] == Pack(n=4)
    assert packs(None) == () and kelvin10(None) is None and kelvin10(2731) == 0.0
    assert packs([{"state": 0, "power": 5}])[0].status == "standby" and packs([{"state": 7}])[0].status is None


def test_a_zendure_with_no_battery_pack_is_not_added_as_a_battery():
    """#502: a SolarFlow reporting no pack is plug-in solar: its Test says so, without the 'is this its address' hint."""
    z = FakeZendure()
    z.props["packNum"] = 0
    assert run(ZendureDriver(cfg("zendure"), z).probe())["soc"] == 64      # a charge level: a pack asleep, still a battery
    z.props["electricLevel"] = 0
    with pytest.raises(LocalApiError, match="no battery pack") as e:
        run(ZendureDriver(cfg("zendure"), z).probe())
    assert "port 80" not in str(e.value)
    z.props["packNum"] = 2
    assert run(ZendureDriver(cfg("zendure"), z).probe())["serial"] == "ZEN123"


def test_zendure_writes_its_serial_first():
    z = FakeZendure()
    d = ZendureDriver(cfg("zendure"), z)
    run(d.apply(Desired(Mode.CHARGE, 500)))
    assert [p for _, p, *_ in z.asked] == ["/properties/report", "/properties/write"]


# ---------------------------------------------------------------- Sessy
class FakeSessy(FakeServer):
    def __init__(self):
        super().__init__()
        self.strategy, self.setpoint = "POWER_STRATEGY_NOM", 0
        self.energy_ok = True
        self.soc = 0.42

    def handle(self, method, path, query, body):
        if path == "/api/v1/power/status":
            return 200, {"status": "ok", "sessy": {"state_of_charge": self.soc, "power": -500, "power_setpoint": self.setpoint,
                                                   "pack_voltage": 51000},
                         "renewable_energy_phase1": {"power": 100}, "renewable_energy_phase2": {"power": 50}, "renewable_energy_phase3": None}
        if path == "/api/v1/power/active_strategy":
            if method == "POST":
                self.strategy = body["strategy"]
            return 200, {"strategy": self.strategy, "status": "ok"}
        if path == "/api/v1/power/setpoint":
            self.setpoint = body["setpoint"]
            return 200, {"status": "ok"}
        if path == "/api/v1/energy/status":
            return (200, {"sessy_energy": {"import_wh": 12000, "export_wh": 10000}}) if self.energy_ok else (500, None)
        if path == "/api/v1/ota/status":
            return 200, {"self": {"installed_firmware": {"version": "1.6.0"}}}
        return 404, None


def test_sessy():
    s, saved = FakeSessy(), []
    d = SessyDriver(cfg("sessy", {"username": "abc", "password": "pw"}), s, on_orig=saved.append)
    a = run(d.read())
    assert a.soc == 42 and a.power_w == 500 and a.pv_w is None and a.pv_ext_w == 150 and a.firmware == "1.6.0" and a.own_kwh == (12, 10)
    assert a.mode is Mode.AUTO and s.asked[0][4]["Authorization"] == "Basic YWJjOnB3"
    run(d.apply(Desired(Mode.CHARGE, 3000)))
    assert saved[-1] == {"strategy": "POWER_STRATEGY_NOM"} and s.strategy == "POWER_STRATEGY_API" and s.setpoint == -2200
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2200
    run(d.apply(Desired(Mode.DISCHARGE, 3000)))
    assert s.setpoint == 1700 and run(d.read()).mode is Mode.DISCHARGE
    run(d.apply(Desired(Mode.HOLD)))
    assert run(d.read()).mode is Mode.HOLD
    run(d.apply(Desired(Mode.AUTO)))
    assert s.strategy == "POWER_STRATEGY_NOM" and saved[-1] is None
    run(d.apply(Desired(Mode.HOLD)))
    s.strategy = "POWER_STRATEGY_ROI"                        # chosen in its app meanwhile: that one goes back (#1195)
    run(d.apply(Desired(Mode.HOLD)))
    assert s.strategy == "POWER_STRATEGY_API"
    run(d.apply(Desired(Mode.AUTO)))
    assert s.strategy == "POWER_STRATEGY_ROI"
    run(d.apply(Desired(Mode.AUTO)))                         # not on the API strategy: nothing sent
    s.strategy = "POWER_STRATEGY_API"
    d2 = SessyDriver(cfg("sessy"), s, orig={"strategy": "POWER_STRATEGY_API"})
    run(d2.apply(Desired(Mode.AUTO)))
    assert s.strategy == "POWER_STRATEGY_NOM"
    s.energy_ok = False
    s.strategy = "POWER_STRATEGY_API"
    s.setpoint = None
    a = run(SessyDriver(cfg("sessy"), s).read())
    assert a.own_kwh is None and a.mode is None and a.firmware is None
    p = run(d.probe())
    assert p["soc"] == 42 and p["max_discharge_w"] == 1700
    s.fail["/api/v1/power/status"] = Resp(200, {"sessy": None})
    with pytest.raises(LocalApiError, match="dongle"):
        run(d.probe())
    s.fail["/api/v1/power/status"] = Resp(200, {"sessy": {"state_of_charge": 2, "power": None}})
    a = run(d.read())
    assert a.soc is None and a.power_w is None and a.pv_ext_w is None
    p = run(d.probe())
    assert p["power_w"] is None


# ---------------------------------------------------------------- Indevolt
class FakeIndevolt(FakeServer):
    def __init__(self):
        super().__init__()
        self.mode = 4
        self.cmd = [0, 0, 0]
        self.accept = True
        self.state = None

    def handle(self, method, path, query, body):
        q = json.loads(unquote(parse_qs(query, keep_blank_values=True).get("config", ["{}"])[0])) if query else {}
        if path == "/rpc/Indevolt.GetData":
            vals = {6000: -800, 6002: 57, 7101: self.mode, 2278: 900, 667: 100, 1501: 400, 9012: 22, 6006: 10, 6007: 8,
                    114: 2400, 115: 2400, 1: "YZ-E2000G2"}
            if self.state is not None:
                vals[6000], vals[6001], vals[6002] = self.state
            return 200, {str(t): vals.get(t) for t in q["t"]}
        if path == "/rpc/Indevolt.SetData":
            assert q["f"] == 16 and q["t"] == 47015
            self.cmd = q["v"]
            return 200, {"result": self.accept}
        if path == "/rpc/Sys.GetConfig":
            return 200, {"device": {"type": "x", "sn": "IND1", "fw": "1.0", "f_ver": "2.0"}}
        return 404, None


def test_indevolt(monkeypatch):
    async def no_sleep(t):
        return None
    import hp.drivers.local_http as lh
    monkeypatch.setattr(lh.asyncio, "sleep", no_sleep)
    f = FakeIndevolt()
    d = IndevoltDriver(cfg("indevolt", {"port": 8080}), f)
    a = run(d.read())
    assert a.soc == 57 and a.power_w == 800 and a.ac_w == -800 and a.pv_w == 400 and a.temp_c == 22 and a.mode is Mode.AUTO
    assert all(m == "POST" for m, *_ in f.asked)
    run(d.apply(Desired(Mode.CHARGE, 3000, target_soc=90)))
    assert f.cmd == [1, 2400, 90]
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 2400
    run(d.apply(Desired(Mode.DISCHARGE, 1000)))
    assert f.cmd == [2, 1000, 10]
    run(d.apply(Desired(Mode.DISCHARGE, 1000, reserve_soc=2)))
    assert f.cmd == [2, 1000, 5]
    run(d.apply(Desired(Mode.HOLD)))
    a = run(d.read())
    assert f.cmd == [0, 0, 0] and a.mode is Mode.HOLD and a.set_power_w == 0
    run(d.apply(Desired(Mode.AUTO)))
    assert run(d.read()).mode is Mode.AUTO
    f.mode = 1
    with pytest.raises(LocalApiError, match="Realtime"):
        run(d.apply(Desired(Mode.CHARGE, 500)))
    f.accept = False
    with pytest.raises(LocalApiError, match="did not accept"):
        run(d.apply(Desired(Mode.HOLD)))
    p = run(d.probe())
    assert p["model"] == "Indevolt SolidFlex/PowerFlex 2000" and p["serial"] == "IND1" and p["firmware"] == "2.0" and p["max_charge_w"] == 2400
    f.fail["/rpc/Sys.GetConfig"] = Resp(200, {"device": "junk"})
    f.fail["/rpc/Indevolt.GetData"] = Resp(200, {"6000": None, "6002": 50, "1": ""})
    p = run(d.probe())
    assert p["serial"] is None and p["model"] == "Indevolt SolidFlex / PowerFlex" and p["power_w"] is None and p["max_charge_w"] is None
    a = run(d.read())
    assert a.power_w is None and a.ac_w is None
    f.fail["/rpc/Indevolt.GetData"] = Resp(200, [1])
    assert not run(d.read()).online


def test_indevolt_direction_comes_from_its_state():
    # #981: the sign of 6000 is not settled for every model: 6001 says which way, where it says
    from hp.drivers.indevolt import battery_w

    for w, state, want in ((-800, 1001, 800), (800, 1001, 800), (800, 1002, -800), (-800, 1002, -800), (800, 1000, -800),
                           (800, None, -800), (None, 1001, None)):
        assert battery_w({"6000": w, "6001": state}) == want, (w, state)
    f = FakeIndevolt()
    d = IndevoltDriver(cfg("indevolt"), f)
    a = run(d.read())
    assert a.own_kwh == (10, 8) and a.temp_c == 22 and a.power_w == 800
    # a first-generation model: its pack's temperature, no 9012
    f.fail["/rpc/Indevolt.GetData"] = Resp(200, {"6000": 450, "6001": 1002, "6002": 64, "7101": 5, "7605": 28.1, "6006": 277.16})
    a = run(d.read())
    assert a.power_w == -450 and a.temp_c == 28.1 and a.own_kwh is None and a.mode is Mode.AUTO


def test_zendure_says_why_a_command_does_nothing():
    """#1205: a PowerHub steers it, or its off-grid socket is in use."""
    z = FakeZendure()
    d = ZendureDriver(cfg("zendure"), z)
    z.props.update({"outputPackPower": 0, "pass": 3, "gridOffPower": 98})
    assert run(d.read()).not_charging is None                      # not asked to charge
    run(d.apply(Desired(Mode.CHARGE, 500)))
    a = run(d.read())
    assert "off-grid socket" in a.not_charging and a.eps_w == 98 and a.ac_port_apart       # (its socket apart from its grid side, #1206)
    z.props["gridOffPower"] = -300                                 # a solar inverter on it
    assert run(d.read()).eps_w == 0
    z.props["gridOffPower"] = 98
    for k, v in (("outputPackPower", 480), ("pass", 0), ("pass", 1), ("gridOffPower", 0), ("inputLimit", 0)):
        was = z.props[k]
        z.props[k] = v
        assert run(d.read()).not_charging is None, k
        z.props[k] = was
    z.props["powerhubStatus"] = 1
    run(d.read())
    run(d.apply(Desired(Mode.DISCHARGE, 300)))                     # paired, but nothing was put back: no complaint
    assert run(d.read()).not_charging is None                      # (not asked to charge)
    run(d.apply(Desired(Mode.CHARGE, 500)))
    z.props["inputLimit"] = 0
    run(d.read())
    with pytest.raises(LocalApiError, match="PowerHub"):
        run(d.apply(Desired(Mode.CHARGE, 500)))


def test_zendure_trimmed_limit_is_not_hems():
    """#471: the SolarFlow trims a limit to its own maximum; only a changed AC mode or a limit put to 0 is HEMS."""
    z = FakeZendure()
    d = ZendureDriver(cfg("zendure"), z)
    run(d.apply(Desired(Mode.DISCHARGE, 1200)))
    z.props["outputLimit"] = 800
    run(d.read())
    run(d.apply(Desired(Mode.DISCHARGE, 1200)))               # no warning
    z.props["acMode"] = 1
    run(d.read())
    with pytest.raises(LocalApiError, match="HEMS"):
        run(d.apply(Desired(Mode.DISCHARGE, 1200)))


def test_indevolt_command_lost_in_a_restart_is_sent_again(monkeypatch):
    """#1204: the realtime command is in the battery's working memory only, and cannot be read back."""
    async def no_sleep(t):
        return None
    import hp.drivers.indevolt as iv
    import hp.drivers.local_http as lh
    monkeypatch.setattr(lh.asyncio, "sleep", no_sleep)
    clock = [1000.0]
    monkeypatch.setattr(iv, "time", type("T", (), {"monotonic": staticmethod(lambda: clock[0])}))
    f = FakeIndevolt()
    d = IndevoltDriver(cfg("indevolt"), f)

    def later(s, state):
        clock[0] += s
        f.state, f.cmd = state, [0, 0, 0]
        run(d.read())
        run(d.renew())
        return f.cmd
    lost = [0, 0, 0]
    assert later(900, (0, 1000, 40)) == lost                          # nothing was asked of it
    assert d.behind(Desired(Mode.HOLD))                               # what it was told before a restart may go on (#1207)
    run(d.apply(Desired(Mode.HOLD)))
    assert d.behind(Desired(Mode.HOLD)) is None and d.behind(Desired(Mode.CHARGE, 1000)) is None
    run(d.apply(Desired(Mode.CHARGE, 1000, target_soc=90)))
    assert d.behind(Desired(Mode.CHARGE, 1000, target_soc=90)) is None
    assert d.behind(Desired(Mode.CHARGE, 1000)) == "to stop at 100% (now 90%)"      # (#1208)
    assert d.behind(Desired(Mode.CHARGE, 1000, target_soc=91), 60) is None and d.behind(Desired(Mode.CHARGE, 1000, target_soc=91), 90)
    assert later(200, (0, 1000, 40)) == lost                          # it may just be slow
    assert later(200, (-1000, 1001, 40)) == lost                      # charging
    assert later(200, (0, 1000, 90)) == lost                          # where it was to stop
    assert later(200, (0, 1000, 40)) == [1, 1000, 90]
    assert later(200, (0, 1000, 40)) == lost                          # not at every cycle
    assert later(200, (0, 1000, None)) == [1, 1000, 90]
    run(d.apply(Desired(Mode.DISCHARGE, 1000, reserve_soc=20)))
    assert later(400, (0, 1000, 20)) == lost and later(1, (0, 1000, 21)) == [2, 1000, 20]
    f.accept = False
    with pytest.raises(LocalApiError):
        later(400, (0, 1000, 60))
    assert f.cmd == [2, 1000, 20]
    f.accept = True
    assert later(200, (0, 1000, 60)) == lost and later(200, (0, 1000, 60)) == [2, 1000, 20]     # tried again, not at once
    f.accept = False
    with pytest.raises(LocalApiError):
        run(d.apply(Desired(Mode.CHARGE, 500)))
    f.accept = True
    assert later(900, (0, 1000, 60)) == lost                          # one that failed: the controller sends it, not the old one
    run(d.apply(Desired(Mode.CHARGE, 0)))
    assert later(900, (0, 1000, 60)) == lost
    run(d.apply(Desired(Mode.HOLD)))
    assert later(900, (0, 1000, 60)) == lost


def test_left_over_from_before_a_restart_is_handed_back(monkeypatch):
    """#479: a Zendure or Indevolt still following HomePower's last command after a restart reads as such, not as Auto."""
    async def no_sleep(t):
        return None
    import hp.drivers.local_http as lh
    monkeypatch.setattr(lh.asyncio, "sleep", no_sleep)
    z = FakeZendure()
    z.props.update(acMode=1, inputLimit=900)
    assert run(ZendureDriver(cfg("zendure"), z, orig={"acMode": 2, "inputLimit": 0, "outputLimit": 0}).read()).mode is Mode.CHARGE
    f, saved = FakeIndevolt(), []
    d = IndevoltDriver(cfg("indevolt"), f, on_orig=saved.append)
    run(d.apply(Desired(Mode.CHARGE, 1000)))
    assert saved[-1] == {"sent": "charge"}
    again = IndevoltDriver(cfg("indevolt"), f, orig=saved[-1])
    assert run(again.read()).mode is Mode.HOLD
    run(again.apply(Desired(Mode.AUTO)))
    assert f.cmd == [0, 0, 0] and again.orig is None


def test_sessy_probe_ignores_an_odd_charge_level():
    """#487: Test connection checks the charge level's range as a read does (0-1 from the API)."""
    s = FakeSessy()
    s.soc = 55
    assert run(SessyDriver(cfg("sessy"), s).probe())["soc"] is None


def test_sessy_odd_firmware_answer_is_not_a_failed_reading():
    """#481: a firmware-status answer of the wrong shape leaves the firmware unknown; the readings still count."""
    s = FakeSessy()
    for odd in ({"self": "x"}, {"self": {"installed_firmware": 3}}):
        s.fail["/api/v1/ota/status"] = Resp(200, odd)
        d = SessyDriver(cfg("sessy"), s)
        a = run(d.read())
        assert a.online and a.firmware is None and a.soc == 42


def test_zendure_hands_back_before_its_first_read():
    """After a restart, Auto may be the first thing sent: its serial is asked for first."""
    z = FakeZendure()
    run(ZendureDriver(cfg("zendure"), z, orig={"acMode": 1, "inputLimit": 0, "outputLimit": 800}).apply(Desired(Mode.AUTO)))
    assert [p for _, p, *_ in z.asked] == ["/properties/report", "/properties/write"]


def test_zendure_charge_at_0_w_and_no_mode_to_hand_back():
    """A charge HomePower sent at 0 W reads back as that charge (not sent again every cycle); an AC mode the SolarFlow did not
    report is not written back as 0 on Auto."""
    z = FakeZendure()
    d = ZendureDriver(cfg("zendure"), z)
    run(d.apply(Desired(Mode.CHARGE, 0)))
    z.props.update(acMode=1, inputLimit=0)
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 0
    z.props.update(acMode=2, outputLimit=0)
    assert run(ZendureDriver(cfg("zendure"), z).read()).mode is Mode.AUTO          # not HomePower's: the device's own
    d2 = ZendureDriver(cfg("zendure"), z, orig={"acMode": 0, "inputLimit": 0, "outputLimit": 300})
    run(d2.apply(Desired(Mode.AUTO)))
    assert z.asked[-1][3]["properties"] == {"inputLimit": 0, "outputLimit": 300, "smartMode": 0}
