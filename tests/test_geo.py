"""geo displays: geo's cloud answers read into each supply's figures (core/geo.py), and the client (drivers/geo_api.py)
against a fake web session: the login, the token sent, logging in again when refused, and each failure."""
import asyncio

import aiohttp
import pytest
from core import geo
from hp.drivers import geo_api as A

LIVE = {"power": [{"type": "ELECTRICITY", "watts": 812, "valueAvailable": True},
                  {"type": "GAS_ENERGY", "watts": 0, "valueAvailable": True},
                  {"type": "WATER", "watts": 1, "valueAvailable": True}, {"type": "ELECTRICITY", "valueAvailable": False}, "x"]}
PERIODIC = {"totalConsumptionList": [{"commodityType": "ELECTRICITY", "totalConsumption": 12345.6789, "valueAvailable": True},
                                     {"commodityType": "GAS_ENERGY", "totalConsumption": 2569646, "valueAvailable": True},
                                     {"commodityType": "ELECTRICITY", "totalConsumption": 1, "valueAvailable": False}],
            "currentCostsElec": [{"duration": "WEEK", "energyAmount": 50, "costAmount": 1500},
                                 {"duration": "DAY", "energyAmount": 7.25, "costAmount": 312.4}],
            "currentCostsGas": [{"duration": "DAY", "energyAmount": 20.5, "costAmount": None}],
            "activeTariffList": [{"commodityType": "ELECTRICITY", "activeTariffPrice": 24.5, "valueAvailable": True},
                                 {"commodityType": "GAS_ENERGY", "activeTariffPrice": None}]}


def test_answers_read():
    r = geo.GeoReading()
    geo.live(LIVE, r)
    geo.periodic(PERIODIC, r)
    e, g = r.supplies["electricity"], r.supplies["gas"]
    assert (e.power_w, e.today_kwh, e.cost_today, e.register, e.rate) == (812, 7.25, 3.12, 12345.679, 0.245)
    assert (g.power_w, g.today_kwh, g.cost_today, g.register, g.rate) == (0, 20.5, None, 2569.646, None)
    assert set(r.view()) == {"electricity", "gas"} and r.view()["electricity"]["power_w"] == 812
    geo.live(None, r)
    with pytest.raises(geo.GeoError):
        geo.periodic(None, r)
    assert geo.systems({"systemDetails": [{"systemId": "s1", "name": "Home", "devices": [1]}, {"systemId": "s2", "devices": []},
                                          {"name": "x"}, "junk"]}) == [("s1", "Home")]
    assert geo.systems(None) == [] and geo._num(True) is None and geo._num(float("nan")) is None
    assert geo.token({"validated": True, "accessToken": "T"}) == "T"
    for bad in (None, {"validated": False, "accessToken": "T"}, {"validated": True, "accessToken": ""}):
        with pytest.raises(geo.GeoAuthError):
            geo.token(bad)


def test_a_reading_the_display_sent_long_ago_is_not_the_power_now(monkeypatch):
    # #978: geo goes on answering with the last reading after the display has stopped sending
    pytest.importorskip("homeassistant.core")        # (or the stand-in test_coordinator_logic.py leaves)
    from hp import ihd_geo as I

    clock = {"mono": 1000.0, "wall": 1_800_000_000.0}
    monkeypatch.setattr(I.time, "monotonic", lambda: clock["mono"])
    monkeypatch.setattr(I.time, "time", lambda: clock["wall"])
    acc = I.GeoAccount(None, {"username": "u", "password": "p", "system_id": "s"}, session=object())
    said = {}

    async def live(_sid):
        return {**LIVE, **said}

    async def periodic(_sid):
        return PERIODIC
    acc.client.live, acc.client.periodic = live, periodic
    assert acc.age() is None and not acc.fresh() and acc.power_w() is None

    def ask(**stamps):
        said.clear()
        said.update(stamps)
        asyncio.run(acc.poll())
        return acc.power_w()
    now = clock["wall"]
    assert ask() == (812, 0.0, "geo display")                                       # the answer does not say when: as before
    assert ask(powerTimestamp=now - 40, latestUtc=now - 20) == (812, 20.0, "geo display")
    assert ask(powerTimestamp=now + 90) == (812, 0.0, "geo display")                # (a clock a little ahead)
    assert ask(powerTimestamp=0, latestUtc="x") == (812, 0.0, "geo display")
    assert ask(powerTimestamp=now - 7200, latestUtc=now - 7000) is None and not acc.fresh()
    assert acc.supply("electricity").today_kwh == 7.25                               # (the day's figures stay)
    clock["mono"] += geo.STALE_S
    assert ask(powerTimestamp=now) == (812, 0.0, "geo display")
    clock["mono"] += geo.STALE_S
    assert acc.power_w() is None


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

    def request(self, method, url, **kw):
        self.asked.append((method, url, kw))
        a = self.answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        return a


LOGIN = Resp(200, {"validated": True, "accessToken": "T1"})


def test_client_login_and_calls():
    async def go():
        s = Session(LOGIN, Resp(200, {"systemDetails": []}), Resp(200, LIVE), Resp(401, None),
                    Resp(200, {"validated": True, "accessToken": "T2"}), Resp(200, PERIODIC))
        c = A.GeoClient(s, "me@example.com", "pw")
        assert await c.systems() == {"systemDetails": []} and await c.live("s1") == LIVE and await c.periodic("s1") == PERIODIC
        m, u, kw = s.asked[0]
        assert (m, u) == ("POST", "https://api.geotogether.com/usersservice/v2/login") and kw["json"] == {"identity": "me@example.com", "password": "pw"}
        assert kw["headers"] == {}
        assert s.asked[1][1].endswith("detail-systems?systemDetails=true") and s.asked[1][2]["headers"] == {"Authorization": "Bearer T1"}
        assert s.asked[2][1].endswith("smets2-live-data/s1") and s.asked[5][1].endswith("smets2-periodic-data/s1")
        assert s.asked[5][2]["headers"] == {"Authorization": "Bearer T2"}                     # (logged in again)
    asyncio.run(go())


@pytest.mark.parametrize("answers, kind, words", [
    ([Resp(401, {"validated": False})], geo.GeoAuthError, "refused the login"),
    ([Resp(503, None)], geo.GeoError, "answered 503"),
    ([Resp(429, None)], geo.GeoError, "answered 429"),                                  # (not a refused login, #238)
    ([LOGIN, Resp(403, None), LOGIN, Resp(403, None)], geo.GeoAuthError, "refused the login"),
    ([LOGIN, Resp(500, ValueError("not json"))], geo.GeoError, "answered 500"),
    ([asyncio.TimeoutError()], geo.GeoError, "no answer from geo"),
    ([aiohttp.ClientConnectionError("refused")], geo.GeoError, "could not reach geo: refused"),
])
def test_client_errors(answers, kind, words):
    async def go():
        with pytest.raises(kind, match=words) as got:
            await A.GeoClient(Session(*answers), "u", "p").live("s1")
        assert got.type is kind                                                         # (a passing error is not a refused login)
    asyncio.run(go())
