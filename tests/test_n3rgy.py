"""n3rgy: its consumer API's answers read into today's and yesterday's totals (core/n3rgy.py), clock changes included,
and the client (drivers/n3rgy_api.py) against a fake web session: the address, parameters and MAC header it sends, and
each answer (readings, no such meter, refused, slow down, an outage, no answer)."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from core import n3rgy as n3
from hp.drivers import n3rgy_api as A

LONDON = ZoneInfo("Europe/London")


def half_hours(start_utc, n, value=0.5):
    """n half hours from start_utc, stamped at their ends as n3rgy does (#758)"""
    return [{"timestamp": (start_utc + timedelta(minutes=30 * (i + 1))).strftime("%Y-%m-%d %H:%M"), "value": value} for i in range(n)]


def test_mac_and_values():
    assert n3.clean_mac("01-23-45-67-89-ab-cd-ef") == "0123456789ABCDEF" and n3.clean_mac(" 01:23:45:67:89:AB:CD:EF ") == "0123456789ABCDEF"
    assert n3.clean_mac("0123") is None and n3.clean_mac("0123456789ABCDEG") is None and n3.clean_mac("") is None
    rows = n3.values({"values": [{"timestamp": "2026-12-04 01:00", "value": "0.25"}, {"timestamp": "2026-12-04 00:30", "value": 0.5},
                                 {"timestamp": "2026-12-04 00:30", "value": 0.75}, {"timestamp": "bad", "value": 1},
                                 {"timestamp": 5, "value": 1}, {"timestamp": "2026-12-04 01:30", "value": None}, "junk",
                                 {"timestamp": "2026-12-04 02:00", "value": True}]})
    assert rows == [(datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc), 0.75), (datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc), 0.25)]
    for bad in (None, {}, {"values": "x"}):
        with pytest.raises(n3.N3Error):
            n3.values(bad)
    assert n3.unit({"unit": "kWh"}, "gas") == "kWh" and n3.unit({"unit": "m3"}, "gas") == "m³" and n3.unit({}, "gas") == "m³"
    assert n3.unit(None, "electricity") == "kWh" and n3._num(float("nan")) is None and n3._num("x") is None


def days(d):
    """yesterday, today and tomorrow's local starts (London) for a local date d (today)."""
    s = lambda x: datetime(x.year, x.month, x.day, tzinfo=LONDON)
    return s(d - timedelta(days=1)), s(d), s(d + timedelta(days=1))


def test_today_and_yesterday_by_local_day():
    yday, today, tomorrow = days(date(2026, 7, 2))                          # (summer: local midnight is 23:00 UTC)
    rows = n3.values({"values": half_hours(datetime(2026, 6, 30, 23, 0, tzinfo=timezone.utc), 48 + 5)})
    r = n3.reading(rows, "kWh", yday, today, tomorrow)
    assert r.yesterday == 24.0 and r.today == 2.5 and r.newest_at == datetime(2026, 7, 2, 1, 0, tzinfo=timezone.utc) and r.newest == 0.5
    part = n3.reading(rows[:30], "kWh", yday, today, tomorrow)
    assert part.yesterday is None and part.yesterday_so_far == 15.0 and part.today is None
    empty = n3.reading([], "m³", yday, today, tomorrow)
    assert empty.today is None and empty.yesterday is None and empty.newest_at is None and empty.unit == "m³"


def test_clock_change_days():
    yday, today, tomorrow = days(date(2026, 3, 30))                         # 29 March 2026: 46 half hours
    short = n3.values({"values": half_hours(datetime(2026, 3, 29, 0, 0, tzinfo=timezone.utc), 46)})
    assert n3.reading(short, "kWh", yday, today, tomorrow).yesterday == 23.0
    assert n3.reading(short[:45], "kWh", yday, today, tomorrow).yesterday is None
    yday, today, tomorrow = days(date(2026, 10, 26))                        # 25 October 2026: 50 half hours
    long_ = n3.values({"values": half_hours(datetime(2026, 10, 24, 23, 0, tzinfo=timezone.utc), 50)})
    assert n3.reading(long_, "kWh", yday, today, tomorrow).yesterday == 25.0
    assert n3.reading(long_[:48], "kWh", yday, today, tomorrow).yesterday is None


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

    def get(self, url, **kw):
        self.asked.append((url, kw))
        a = self.answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        return a


def test_client_request():
    async def go():
        s = Session(Resp(200, {"values": []}), Resp(404, None))
        c = A.N3rgyClient(s, "0123456789ABCDEF")
        assert await c.consumption("electricity", date(2026, 12, 2), date(2026, 12, 5)) == {"values": []}
        assert await c.consumption("gas", date(2026, 12, 2), date(2026, 12, 5)) is None             # (no gas meter)
        url, kw = s.asked[0]
        assert url == "https://consumer-api.data.n3rgy.com/electricity/consumption/1" and s.asked[1][0].endswith("/gas/consumption/1")
        assert kw["params"] == {"start": "20261202", "end": "20261205", "output": "json"} and kw["headers"] == {"Authorization": "0123456789ABCDEF"}
    asyncio.run(go())


@pytest.mark.parametrize("answer, kind, words", [
    (Resp(401, None), n3.N3AuthError, "sign the home up"),
    (Resp(403, None), n3.N3AuthError, "refused"),
    (Resp(429, None), n3.N3Error, "slow down"),
    (Resp(500, None), n3.N3Error, "answered 500"),
    (Resp(200, ValueError("not json")), n3.N3Error, "not one"),
    (asyncio.TimeoutError(), n3.N3Error, "no answer from n3rgy"),
    (aiohttp.ClientConnectionError("refused"), n3.N3Error, "could not reach n3rgy: refused"),
])
def test_client_errors(answer, kind, words):
    async def go():
        with pytest.raises(kind, match=words):
            await A.N3rgyClient(Session(answer), "M").consumption("electricity", date(2026, 1, 1), date(2026, 1, 2))
    asyncio.run(go())
