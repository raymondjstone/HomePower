"""APsystems EZHI over its local API (#466): a fake EZHI that answers as APsystems' local API manual describes (numbers as
strings or numbers, {"data": ..., "message": "SUCCESS"}), follows /setPower only in Local Mode, and can fail."""
import asyncio

import aiohttp
import pytest

from one_loop import run
from core.models import Capabilities, Desired, DeviceConfig, Mode
from core.serde import ValidationError, device_from_dict
from hp.drivers.apsystems import EzhiDriver, EzhiError, MAX_POWER_W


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


class FakeEzhi:
    """The EZHI's web server as an aiohttp session: GET only, by path."""

    def __init__(self):
        self.local = True
        self.power = "0"                    # what /getPower holds (its own sign: + out)
        self.out = {"batSoc": "62", "batSoh": 98, "batP": "-350", "ogP": "-500", "pvP": 150, "batTemp": "21.5",
                    "devTemp": 34, "batCTE": "120.5", "batDTE": 101.25}
        self.info = {"deviceId": "E07000012345", "devVer": "EZHI_1.2.3", "batteryCapacity": "2.68"}
        self.asked, self.fail, self.power_body = [], {}, None

    def get(self, url, params=None, headers=None, timeout=None):
        path = url.split(":80", 1)[1]
        self.asked.append((path, params, headers))
        if path in self.fail:
            f = self.fail[path]
            if isinstance(f, BaseException):
                raise f
            return f
        if path == "/getOutputData":
            return Resp(200, {"data": dict(self.out), "message": "SUCCESS", "deviceId": "E07000012345"})
        if path == "/getDeviceInfo":
            return Resp(200, {"data": dict(self.info), "message": "SUCCESS"})
        if path == "/getPower":
            return Resp(200, {"data": self.power_body if self.power_body is not None else {"power": self.power}, "message": "SUCCESS"})
        if path == "/setPower":
            if self.local:                  # (it answers SUCCESS whatever its mode, but follows only in Local Mode)
                self.power = str(params["p"])
            return Resp(200, {"data": {}, "message": "SUCCESS"})
        return Resp(404, {})


def drv(fake, max_c=800, max_d=1000):
    cfg = DeviceConfig("ez", "EZHI", "apsystems_ezhi", Capabilities(2680, max_c, max_d, 10),
                       extra={"driver": "apsystems_ezhi", "connection": {"host": "192.168.1.70", "port": 80}})
    return EzhiDriver(cfg, fake)


def test_reading_turns_its_signs_into_homepowers():
    f = FakeEzhi()
    d = drv(f)
    a = run(d.read())
    assert a.online and a.soc == 62 and a.power_w == -350 and a.pv_w == 150 and a.ac_w == 500      # (-500 out on its port: + into the house)
    assert a.temp_c == 21.5 and a.soh == 98 and a.own_kwh == (120.5, 101.25) and a.firmware == "EZHI_1.2.3"
    assert a.mode is Mode.AUTO and a.set_power_w == 0                     # 0 W, not set by HomePower: Auto
    assert d.last_quota["batP"] == "-350" and d.QUOTA_NAMES["ogP"][1] == "W"
    assert all(h == {"Connection": "close"} for _, _, h in f.asked)       # a fresh connection each time
    n = len([p for p, _, _ in f.asked if p == "/getDeviceInfo"])
    run(d.read())
    assert len([p for p, _, _ in f.asked if p == "/getDeviceInfo"]) == n  # its firmware: not asked every cycle
    f.out.update(batSoc="250", batCTE=None, batP="nan", ogP=True)
    a = run(d.read())
    assert a.soc is None and a.own_kwh is None and a.power_w is None and a.ac_w is None


def test_firmware_unreadable_does_not_take_it_offline():
    f = FakeEzhi()
    f.fail["/getDeviceInfo"] = Resp(500, {})
    a = run(drv(f).read())
    assert a.online and a.firmware is None and a.soc == 62


def test_commands_and_their_sign():
    f = FakeEzhi()
    d = drv(f)
    run(d.apply(Desired(Mode.CHARGE, 600)))
    assert f.power == "-600"                                              # its own sign: - takes power in
    a = run(d.read())
    assert a.mode is Mode.CHARGE and a.set_power_w == 600
    run(d.apply(Desired(Mode.DISCHARGE, 5000)))                           # capped at the battery's limit
    assert f.power == "1000" and run(d.read()).mode is Mode.DISCHARGE
    run(d.apply(Desired(Mode.CHARGE)))                                    # no power given: its limit
    assert f.power == "-800"
    run(d.apply(Desired(Mode.HOLD)))
    a = run(d.read())
    assert f.power == "0" and a.mode is Mode.HOLD and a.set_power_w == 0   # 0 W set as Hold reads as Hold
    run(d.apply(Desired(Mode.AUTO)))
    assert run(d.read()).mode is Mode.AUTO                                # ... and as Auto after a hand-back
    big = drv(FakeEzhi(), max_c=5000, max_d=5000)
    run(big.apply(Desired(Mode.DISCHARGE, 3000)))
    assert big._session.power == str(MAX_POWER_W)                         # never past what the API takes


def test_a_command_it_did_not_take_says_why():
    f = FakeEzhi()
    f.local = False
    with pytest.raises(EzhiError, match="Local Mode"):
        run(drv(f).apply(Desired(Mode.CHARGE, 500)))
    f.power_body = {"limit": "7"}                                         # a firmware that names it differently: its one number
    assert run(drv(f).read()).set_power_w == 7
    f.power_body = {"a": "1", "b": "2"}                                   # none that can be told apart: not known
    a = run(drv(f).read())
    assert a.mode is None and a.set_power_w is None
    run(drv(f).apply(Desired(Mode.HOLD)))                                 # (not known after sending: not taken for a refusal)


@pytest.mark.parametrize("answer, words", [
    (Resp(503, {}), "HTTP 503"),
    (Resp(200, ValueError("not json")), "not json"),
    (Resp(200, ["x"]), "not the EZHI's API"),
    (Resp(200, {"message": "FAILED", "data": {}}), "'FAILED'"),
    (Resp(200, {"message": "SUCCESS", "data": "x"}), "without its data"),
    (asyncio.TimeoutError(), "getOutputData: no answer in time"),        # (plain words, never the exception's name, #550)
    (aiohttp.ClientConnectionError("refused"), "refused"),
])
def test_failures_read_as_offline_and_are_said(answer, words):
    f = FakeEzhi()
    f.fail["/getOutputData"] = answer
    d = drv(f)
    assert not run(d.read()).online
    assert d.last_error is not None
    with pytest.raises(EzhiError, match=words):
        run(d.probe())
    with pytest.raises(EzhiError, match="Local Mode"):
        run(d.probe())


def test_probe_reports_what_it_can():
    f = FakeEzhi()
    info = run(drv(f).probe())
    assert info["serial"] == "E07000012345" and info["capacity_wh"] == 2680 and info["model"] == "EZHI" and info["control"]
    assert info["max_charge_w"] == info["max_discharge_w"] == MAX_POWER_W and info["soc"] == 62 and info["ac_w"] == 500
    f.info = {"deviceId": "", "batteryCapacity": "0"}
    info = run(drv(f).probe())
    assert info["serial"] is None and info["capacity_wh"] is None and info["firmware"] is None
    run(drv(f).close())


def test_its_settings_are_checked():
    base = {"device_id": "ez", "name": "EZHI", "kind": "apsystems_ezhi", "capacity_wh": 2680, "max_charge_w": 1200, "max_discharge_w": 1200}
    d = device_from_dict({**base, "connection": {"host": " 192.168.1.70 ", "serial": "E07"}})
    assert d.extra["connection"] == {"host": "192.168.1.70", "port": 80, "serial": "E07"} and Mode.DISCHARGE in d.caps.supported_modes
    assert device_from_dict({**base, "connection": {"host": "ezhi.local", "port": 8080}}).extra["connection"]["port"] == 8080
    for bad in ({}, {"host": ""}, {"host": "192.168.1.70/x"}, {"host": "a@b"}, {"host": "x", "port": 0}):
        with pytest.raises(ValidationError):
            device_from_dict({**base, "connection": bad})


def test_an_ipv6_address_is_written_in_brackets():
    # without them the port could not be told from the address, and no request ever got there (#716)
    for host, base in (("fe80::12", "http://[fe80::12]:80"), ("[fe80::12]", "http://[fe80::12]:80"), ("ezhi.lan", "http://ezhi.lan:80")):
        cfg = DeviceConfig("ez", "EZHI", "apsystems_ezhi", Capabilities(2680, 800, 1000, 10),
                           extra={"driver": "apsystems_ezhi", "connection": {"host": host}})
        assert EzhiDriver(cfg, FakeEzhi())._base == base
