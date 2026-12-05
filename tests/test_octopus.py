"""The Octopus Home Mini: Kraken's GraphQL answers read into meters and one reading (core/octopus.py), and the client
(drivers/octopus_api.py) against a fake web session: the token got with the API key and sent, renewed before it expires
and once more when refused, the queries sent with their variables, and each kind of failure."""
import asyncio
import base64
import json
import time
from datetime import datetime, timezone

import aiohttp
import pytest
from core import octopus as octo
from hp.drivers import octopus_api as A


def jwt(exp):
    body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{body}.sig"


ACCOUNT = {"data": {"account": {
    "electricityAgreements": [
        {"meterPoint": {"mpan": "1100", "meters": [{"serialNumber": "21L1", "smartImportElectricityMeter": {"deviceId": "00-AA"}},
                                                   {"serialNumber": "old", "smartImportElectricityMeter": None},
                                                   {"serialNumber": "dup", "smartImportElectricityMeter": {"deviceId": "00-AA"}}]}},
        {"meterPoint": None}, "junk"],
    "gasAgreements": [{"meterPoint": {"mprn": "2200", "meters": []}}, {"meterPoint": None}]}}}
ROWS = {"data": {"smartMeterTelemetry": [
    {"readAt": "2026-12-04T00:30:00+00:00", "consumption": "1000500", "consumptionDelta": "250", "demand": "300", "export": "0"},
    {"readAt": "2026-12-04T00:00:00Z", "consumption": "1000250", "consumptionDelta": "251", "demand": "100", "export": None},
    {"readAt": "bad", "consumptionDelta": "999"},
    {"readAt": None, "consumptionDelta": "999"},
    {"readAt": "2026-12-04T01:00:00", "consumptionDelta": "999"},          # (no zone: left out)
    "junk"]}}


def test_account_meters_and_gas():
    found, gas = octo.meters(ACCOUNT)
    assert [(m.device_id, m.mpan, m.serial) for m in found] == [("00-AA", "1100", "21L1")] and gas == 1
    with pytest.raises(octo.OctoError, match="no such account"):
        octo.meters({"data": {"account": None}})
    assert octo.meters({"data": {"account": {}}}) == ([], 0)


def test_telemetry_read_into_one_reading():
    r = octo.telemetry(ROWS)
    assert r.power_w == 300 and r.today_kwh == 0.501 and r.import_kwh == 1000.5 and r.export_kwh == 0.0     # (a register of 0 is a reading, #236)
    assert r.read_at == datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc)
    assert octo.telemetry({"data": {"smartMeterTelemetry": []}}) is None
    assert octo.telemetry({"data": {"smartMeterTelemetry": None}}) is None
    one = octo.telemetry({"data": {"smartMeterTelemetry": [{"readAt": "2026-12-04T00:00:00Z", "demand": True, "export": "12000",
                                                            "consumption": "nan"}]}})
    assert one.power_w is None and one.today_kwh == 0 and one.export_kwh == 12.0 and one.import_kwh is None


def test_errors_checks_and_tokens():
    with pytest.raises(octo.OctoAuthError, match="KT-CT-1139"):
        octo.check({"errors": [{"message": "Invalid", "extensions": {"errorCode": "KT-CT-1139"}}]})
    with pytest.raises(octo.OctoError, match=r"Octopus answered: Too many \(KT-CT-1199\)"):
        octo.check({"errors": [{"message": "Too many", "extensions": {"errorCode": "KT-CT-1199"}}]})
    with pytest.raises(octo.OctoError, match="answered: error$"):
        octo.check({"errors": ["odd"]})
    for bad in (None, [], {"data": None}):
        with pytest.raises(octo.OctoError):
            octo.check(bad)
    with pytest.raises(octo.OctoError, match="no token"):
        octo.token({"data": {"obtainKrakenToken": {"token": ""}}})
    assert octo.token({"data": {"obtainKrakenToken": {"token": "t"}}}) == "t"
    assert octo.jwt_expiry(jwt(1700000000)) == 1700000000.0
    assert octo.jwt_expiry("nodots") is None and octo.jwt_expiry("a.!!!.c") is None and octo.jwt_expiry(jwt("soon")) is None
    assert octo.valid_account("A-1234ABCD") and not octo.valid_account("a-1234abcd") and not octo.valid_account("A-12")
    assert octo.valid_key("sk_live_" + "x" * 24) and not octo.valid_key("sk_test_" + "x" * 24) and not octo.valid_key("")
    assert octo._num("1.5") == 1.5 and octo._num("x") is None and octo._num(float("inf")) is None and octo._num(None) is None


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
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def post(self, url, **kw):
        self.asked.append((url, kw))
        a = self.answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        return a


def tok(t):
    return Resp(200, {"data": {"obtainKrakenToken": {"token": t}}})


def test_client_token_queries_and_renewal():
    async def go():
        t1, t2 = jwt(time.time() + 3600), jwt(time.time() + 3600)
        s = Session(tok(t1), Resp(200, ACCOUNT), Resp(200, ROWS))
        c = A.OctopusClient(s, "sk_live_key")
        assert octo.meters(await c.account("A-1234ABCD"))[0][0].device_id == "00-AA"
        start = datetime(2026, 12, 4, tzinfo=timezone.utc)
        assert octo.telemetry(await c.telemetry("00-AA", start, start)).power_w == 300
        (u0, k0), (u1, k1), (u2, k2) = s.asked
        assert u0 == A.URL and k0["json"]["variables"] == {"key": "sk_live_key"} and k0["headers"] == {}
        assert k1["headers"] == {"Authorization": t1} and k1["json"]["variables"] == {"n": "A-1234ABCD"}
        assert k2["json"]["variables"] == {"d": "00-AA", "s": start.isoformat(), "e": start.isoformat()} and len(s.asked) == 3
        # near its expiry: a new token first
        c._expires = time.time() + 10
        s.answers += [tok(t2), Resp(200, ROWS)]
        await c.telemetry("00-AA", start, start)
        assert s.asked[3][1]["json"]["variables"] == {"key": "sk_live_key"} and s.asked[4][1]["headers"] == {"Authorization": t2}
        # refused with the token: a new one, asked once more
        s.answers += [Resp(200, {"errors": [{"message": "x", "extensions": {"errorCode": "KT-CT-1111"}}]}), tok(t1), Resp(200, ROWS)]
        await c.telemetry("00-AA", start, start)
        assert s.asked[-1][1]["headers"] == {"Authorization": t1}
        # a token with no expiry in it: an hour
        c2 = A.OctopusClient(Session(tok("plain"), Resp(200, ROWS)), "k")
        await c2.telemetry("d", start, start)
        assert 3500 < c2._expires - time.time() <= 3600
    asyncio.run(go())


@pytest.mark.parametrize("answer, kind, words", [
    (Resp(429, {}), octo.OctoError, "slow down"),
    (Resp(401, ValueError("not json")), octo.OctoAuthError, "refused the API key"),
    (Resp(502, None), octo.OctoError, "answered 502"),
    (Resp(200, {"errors": [{"message": "Invalid", "extensions": {"errorCode": "KT-CT-1139"}}]}), octo.OctoAuthError, "KT-CT-1139"),
    (asyncio.TimeoutError(), octo.OctoError, "no answer from Octopus"),
    (aiohttp.ClientConnectionError("refused"), octo.OctoError, "could not reach Octopus: refused"),
])
def test_client_errors(answer, kind, words):
    async def go():
        with pytest.raises(kind, match=words):
            await A.OctopusClient(Session(answer), "k").account("A-1")
    asyncio.run(go())
