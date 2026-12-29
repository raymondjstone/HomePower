"""Lowest-carbon charging (#124)."""
from datetime import datetime, time, timedelta, timezone

from core.carbon import api_url, carbon_at, greenest_window, parse_carbon, rank
from core.engine import DevIn, Settings, World, compute
from core.goals import Goal
from core.models import Actual, Capabilities, DeviceConfig, Mode
from core.planner import Need, plan_charge
from core.rates import RateTable, Slot
from core.settings import SettingsError, build, clean

import pytest

UTC = timezone.utc
T = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)
H = timedelta(minutes=30)


def test_api_url_starts_at_the_current_half_hour_in_utc():
    assert api_url(datetime(2026, 11, 10, 22, 47, tzinfo=timezone(timedelta(hours=1)))) == \
        "https://api.carbonintensity.org.uk/intensity/2026-11-10T21:30Z/fw48h"


def test_parse_carbon_reads_the_eso_reply_and_common_shapes():
    eso = {"data": [{"from": "2026-11-10T22:00Z", "to": "2026-11-10T22:30Z", "intensity": {"forecast": 180, "actual": None, "index": "moderate"}},
                    {"from": "2026-11-10T22:30Z", "to": "2026-11-10T23:00Z", "intensity": {"forecast": None, "actual": 150}},
                    {"from": "2026-11-10T22:30Z", "to": "2026-11-10T23:00Z", "intensity": {"forecast": 140}},     # listed twice: kept once
                    {"from": "junk", "intensity": {"forecast": 1}}, {"from": "2026-11-10T23:00Z", "intensity": "x"},
                    {"from": "2026-11-10T23:00Z", "intensity": 99999}, {"from": "2026-11-10T23:00Z", "intensity": True},
                    {"from": "2026-11-10T23:00Z", "intensity": [1]}, "x"]}
    s = parse_carbon(eso)
    assert [(x.start, x.price) for x in s] == [(T, 180.0), (T + H, 150.0)]
    flat = parse_carbon({"forecast": [{"start": "2026-11-10T22:00:00", "value": "90"}]}, timezone(timedelta(hours=1)))
    assert flat == [Slot(T - timedelta(hours=1), T - timedelta(hours=1) + H, 90.0)]       # no end: a half-hour; no zone: local
    hourly = parse_carbon({"forecast": [{"datetime": (T + 2 * i * H).isoformat(), "value": 90 + i} for i in range(3)]})   # hours without an end
    assert hourly == [Slot(T + 2 * i * H, T + 2 * (i + 1) * H, 90.0 + i) for i in range(3)]
    assert parse_carbon({"forecast": [{"start": "2026-11-10T22:00:00", "value": 10 ** 400}]}) == []
    assert parse_carbon(None) == [] and parse_carbon({"data": "x"}) == []
    at = carbon_at(s)
    assert at(T + timedelta(minutes=10)) == 180.0 and at(T + timedelta(hours=5)) is None
    assert greenest_window(s, T) == s[1] and greenest_window(s, T + timedelta(days=2)) is None


def _slots():
    # dearer but cleaner at 22:00, cheaper but dirtier at 23:00
    return [Slot(T, T + H, 0.10), Slot(T + 2 * H, T + 3 * H, 0.08)]


def test_rank_blends_price_and_carbon():
    sl = _slots()
    g = carbon_at([Slot(T, T + H, 50.0), Slot(T + 2 * H, T + 3 * H, 300.0)])
    by_price = sorted(sl, key=rank(sl, g, 0.0))
    assert by_price[0].price == 0.08
    by_carbon = sorted(sl, key=rank(sl, g, 1.0))
    assert by_carbon[0].price == 0.10
    assert sorted(sl, key=rank(sl, None, 1.0))[0].price == 0.08           # no forecast: cheapest
    assert sorted(sl, key=rank(sl, lambda t: None, 1.0))[0].price == 0.08   # a forecast that does not reach: cheapest
    assert rank([], g, 1.0)(sl[0])[0] == 0.10
    # a slot outside the forecast counts as average carbon; equal prices and carbon: by time
    same = [Slot(T, T + H, 0.1), Slot(T + 4 * H, T + 5 * H, 0.1)]
    k = rank(same, carbon_at([Slot(T, T + H, 100.0)]), 0.5)
    assert sorted(same, key=k)[0].start == T


def test_goals_charge_in_the_greenest_half_hours_when_weighted():
    need = [Need("a", 50, 10000, 3000, 60)]                                  # 1 kWh: one half-hour at 3 kW is enough
    g = carbon_at([Slot(T, T + H, 50.0), Slot(T + 2 * H, T + 3 * H, 300.0)])
    allocs, _ = plan_charge(T, T + 4 * H, need, _slots())
    assert allocs[0].start == T + 2 * H
    allocs, _ = plan_charge(T, T + 4 * H, need, _slots(), key=rank(_slots(), g, 1.0))
    assert allocs[0].start == T


def _world(**kw):
    caps = Capabilities(10000, 3000, 3000, 10)
    d = DevIn(DeviceConfig("a", "a", "x", caps, extra={}), Actual(online=True, soc=50.0, power_w=0.0, mode=Mode.AUTO))
    goal = Goal("night", frozenset(), 60, time(7))
    rates = RateTable([Slot(T, T + H, 0.10), Slot(T + H, T + 2 * H, 0.08)])
    return World(now=T, devices=[d], goals=[goal], rates=rates, **kw)


def test_the_engine_uses_the_carbon_forecast_and_says_so():
    g = carbon_at([Slot(T, T + H, 50.0), Slot(T + H, T + 2 * H, 300.0)])
    res = compute(_world(settings=Settings(import_limit_w=None, carbon_weight=1.0), carbon_at=g))
    assert res.wants["a"].mode is Mode.CHARGE                                # the greenest half-hour is now
    assert any("100% carbon" in n for n in res.notes)
    two = _world(settings=Settings(import_limit_w=None, carbon_weight=1.0), carbon_at=g)
    two.goals.append(Goal("evening", frozenset(), 55, time(6)))
    assert sum("100% carbon" in n for n in compute(two).notes) == 1          # said once, not once per goal (#1121)
    res = compute(_world(settings=Settings(import_limit_w=None, carbon_weight=1.0)))
    assert "a" not in res.wants and any("no carbon forecast" in n for n in res.notes)
    res = compute(_world(settings=Settings(import_limit_w=None), carbon_at=g))
    assert "a" not in res.wants and not any("carbon" in n for n in res.notes)


def test_carbon_settings():
    assert clean({"carbon_weight": "40", "carbon_online": "on", "carbon_entity": " sensor.ci "}) == \
        {"carbon_weight": 40, "carbon_online": True, "carbon_entity": "sensor.ci"}
    with pytest.raises(SettingsError):
        clean({"carbon_weight": 150})
    s = build({"carbon_weight": 40, "carbon_online": True})
    assert s.engine.carbon_weight == 0.4 and s.carbon_online and build({}).engine.carbon_weight == 0.0
