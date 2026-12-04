"""The HomeWizard Wi-Fi P1 meter: its answers read into one reading (core/homewizard.py), for API v1 and v2 alike, and the
client (drivers/homewizard_api.py) against a fake web session: the addresses, headers and certificate it uses, and each
answer the meter can give (a reading, the Local API off, waiting for the button, a refused token, no answer)."""
import asyncio
import ssl
from datetime import datetime

import aiohttp
import pytest
from core import homewizard as hw
from hp.drivers import homewizard_api as A

# as the documentation's own examples (api-documentation.homewizard.com)
V1 = {"wifi_ssid": "Home", "wifi_strength": 100, "smr_version": 50, "meter_model": "ISKRA  2M550T-101", "unique_id": "00112233",
      "active_tariff": 2, "total_power_import_kwh": 13779.338, "total_power_import_t1_kwh": 10830.511,
      "total_power_import_t2_kwh": 2948.827, "total_power_export_kwh": 1234.567, "total_power_export_t1_kwh": 1000.0,
      "total_power_export_t2_kwh": 234.567, "active_power_w": -678, "active_power_l1_w": -676, "active_power_l2_w": 133,
      "active_power_l3_w": 18, "active_voltage_l1_v": 235.4, "active_current_l1_a": -4.0, "active_frequency_hz": 50,
      "any_power_fail_count": 4, "total_gas_m3": 2569.646, "gas_timestamp": 210606140010,
      "external": [{"unique_id": "FFEE", "type": "water_meter", "timestamp": 210606140010, "value": 123.0, "unit": "m3"}]}
V2 = {"protocol_version": 50, "meter_model": "ISKRA 2M550T-101", "unique_id": "00112233", "timestamp": "2024-06-28T14:12:34",
      "tariff": 1, "energy_import_kwh": 13779.338, "energy_import_t1_kwh": 10830.511, "energy_export_kwh": 0,
      "power_w": 543, "power_l1_w": 543, "voltage_v": 228.7, "current_a": 2.4, "frequency_hz": 50,
      "external": [{"unique_id": "AA", "type": "gas_meter", "timestamp": "2024-06-28T14:00:00", "value": 2569.646, "unit": "m3"}]}


def test_v1_and_v2_answers_read_the_same_way():
    r = hw.parse(V1)
    assert r.power_w == -678 and r.phases_w == {1: -676, 2: 133, 3: 18} and r.voltage_v == {1: 235.4} and r.current_a == {1: -4.0}
    assert r.import_kwh == 13779.338 and r.export_kwh == 1234.567 and r.tariff == 2 and r.frequency_hz == 50
    assert r.tariff_kwh == {"import_t1": 10830.511, "import_t2": 2948.827, "export_t1": 1000.0, "export_t2": 234.567}
    assert r.gas_m3 == 2569.646 and r.gas_at == datetime(2021, 6, 6, 14, 0, 10)     # (v1's own gas figure: the water meter is not gas)
    assert r.meter_model == "ISKRA  2M550T-101" and r.protocol == 50 and r.wifi_strength == 100 and r.power_fails == 4
    r2 = hw.parse(V2)
    assert r2.power_w == 543 and r2.import_kwh == 13779.338 and r2.export_kwh == 0 and r2.tariff == 1 and r2.voltage_v == {1: 228.7}
    assert r2.gas_m3 == 2569.646 and r2.gas_at == datetime(2024, 6, 28, 14, 0) and r2.tariff_kwh == {"import_t1": 10830.511}
    view = r.view()
    assert view["phases_w"] == {"1": -676, "2": 133, "3": 18} and view["gas_at"] == "2021-06-06T14:00:10" and r2.view()["wifi_strength"] is None


def test_odd_answers():
    assert hw.parse({"active_power_l1_w": 100, "active_power_l2_w": 50}).power_w == 150      # no total: the phases added up
    assert hw.parse({"total_gas_m3": 12.5}).gas_m3 == 12.5 and hw.parse({"total_gas_m3": 12.5}).gas_at is None
    r = hw.parse({"power_w": 5, "active_tariff": True, "meter_model": "  ", "power_l1_w": float("nan"), "wifi_strength": float("inf"),
                  "external": [{"type": "gas_meter", "unit": "GJ", "value": 3}, "x", {"type": "gas_meter", "unit": "m³", "value": "7"}]})
    assert r.tariff is None and r.meter_model is None and r.phases_w == {} and r.wifi_strength is None and r.gas_m3 is None
    assert hw.parse({"power_w": 1, "external": [{"type": "gas_meter", "unit": "m³", "value": 7, "timestamp": "not a time"}]}).gas_m3 == 7
    for bad in ([], None, {}, {"wifi_strength": 80}):
        with pytest.raises(hw.HwError):
            hw.parse(bad)
    assert hw.stamp(True) is None and hw.stamp(999999999999) is None and hw.stamp("") is None and hw.stamp(None) is None
    assert hw.stamp("2024-06-28T14:12:34+02:00") == datetime(2024, 6, 28, 14, 12, 34)


def test_device_info_and_hosts():
    info = hw.device_info({"product_type": "HWE-P1", "product_name": "P1 Meter", "serial": "3C39E7AABBCC", "firmware_version": "5.18",
                           "api_version": "v1"})
    assert info == {"product_type": "HWE-P1", "product_name": "P1 Meter", "serial": "3c39e7aabbcc", "firmware_version": "5.18", "api_version": "v1"}
    for bad in (None, [], {"product_type": "HWE-P1", "serial": "not hex"}, {"serial": "3c39e7aabbcc"}):
        with pytest.raises(hw.HwError):
            hw.device_info(bad)
    assert all(hw.valid_host(h) for h in ("192.168.1.50", "p1meter-aabbcc.local", "fe80::1", "[fe80::1]"))
    assert not any(hw.valid_host(h) for h in ("", "http://192.168.1.50", "192.168.1.50/api", "a b", "-x"))
    assert hw.TOKEN_RX.fullmatch("0123456789ABCDEF0123456789ABCDEF")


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


class Session:
    """Answers each request with the next of `answers` (a Resp, or an exception to raise), and keeps what was asked."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def request(self, method, url, **kw):
        self.asked.append((method, url, kw))
        a = self.answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        return a


def test_client_v1_v2_and_pairing():
    async def go():
        s = Session(Resp(200, {"product_type": "HWE-P1"}), Resp(200, V1))
        c = A.HomeWizardClient(s, "192.168.1.50")
        assert (await c.info())["product_type"] == "HWE-P1" and (await c.measurement())["active_power_w"] == -678
        assert [(m, u) for m, u, _ in s.asked] == [("GET", "http://192.168.1.50/api"), ("GET", "http://192.168.1.50/api/v1/data")]
        assert s.asked[0][2]["headers"] == {} and s.asked[0][2]["ssl"] is False           # v1: plain HTTP, no token
        tls = A.tls_context()
        assert tls.verify_mode == ssl.CERT_REQUIRED and not tls.check_hostname           # HomeWizard's CA, not the name
        s = Session(Resp(200, V2))
        c = A.HomeWizardClient(s, "fe80::1", "AB" * 16, tls)
        assert (await c.measurement())["power_w"] == 543
        method, url, kw = s.asked[0]
        assert url == "https://[fe80::1]/api/measurement" and kw["ssl"] is tls
        assert kw["headers"] == {"X-Api-Version": "2", "Authorization": "Bearer " + "AB" * 16}
        s = Session(Resp(403, {"error": "user:creation-not-enabled"}), Resp(200, {"token": "CD" * 16, "name": "local/homepower"}))
        c = A.HomeWizardClient(s, "192.168.1.50")
        with pytest.raises(A.HwPairWaiting):
            await c.pair()
        assert await c.pair() == "CD" * 16
        assert s.asked[0][1] == "https://192.168.1.50/api/user" and s.asked[0][2]["json"] == {"name": "local/homepower"}
        assert s.asked[0][2]["ssl"] is True and "Authorization" not in s.asked[0][2]["headers"]   # (no context given: the system's)
        with pytest.raises(hw.HwError, match="did not give a token"):
            await A.HomeWizardClient(Session(Resp(200, {"name": "x"})), "h").pair()
    asyncio.run(go())


@pytest.mark.parametrize("answer, kind, words", [
    (Resp(401, {"error": "user:unauthorized"}), A.HwAuthError, "pair it again"),
    (Resp(403, {"error": {"id": 202, "description": "API not enabled"}}), A.HwDisabledError, "Local API is off"),
    (Resp(500, ValueError("not json")), hw.HwError, "answered 500"),
    (Resp(404, {"error": "request:not-found"}), hw.HwError, r"answered 404 \(request:not-found\)"),
    (asyncio.TimeoutError(), hw.HwError, "no answer from h"),
    (aiohttp.ClientConnectionError("refused"), hw.HwError, "could not reach h: refused"),
])
def test_client_errors(answer, kind, words):
    async def go():
        with pytest.raises(kind, match=words):
            await A.HomeWizardClient(Session(answer), "h").measurement()
    asyncio.run(go())
