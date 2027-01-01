"""Cold-weather planning: forecast parsing, learning how cold affects use, and the raised goal target."""
import asyncio
import types
from datetime import date, datetime, time, timedelta, timezone

import pytest

from hp.core.goals import Goal
from hp.core.weather import (ColdModel, TempLog, boost_points, cold_extra_wh, degree_days, parse_open_meteo, pick_tomorrow,
                             recent_degree_days, to_celsius)

TOMORROW = date(2026, 11, 11)
UTC = timezone.utc


def test_degree_days_and_units():
    assert degree_days(5) == 13 and degree_days(22) == 0
    assert round(to_celsius(32, "°F"), 1) == 0.0 and to_celsius(7, "°C") == 7 and round(to_celsius(280.15, "K"), 2) == 7.0
    assert to_celsius(7, ["F"]) == 7                                        # a unit that is no text


def test_tomorrow_from_a_daily_forecast_uses_the_mean_of_high_and_low():
    fc = [{"datetime": "2026-11-10T00:00:00+00:00", "temperature": 12, "templow": 6},
          {"datetime": "2026-11-11T00:00:00+00:00", "temperature": 4, "templow": -2},
          {"datetime": "2026-11-12T00:00:00+00:00", "temperature": 1, "templow": -5}]
    assert pick_tomorrow(fc, TOMORROW, UTC) == 1.0


def test_tomorrow_from_an_hourly_forecast_and_in_fahrenheit():
    fc = [{"datetime": f"2026-11-11T{h:02d}:00:00+00:00", "temperature": t} for h, t in ((0, 36), (6, 32), (12, 41), (18, 39))]
    fc.append({"datetime": "2026-11-12T00:00:00+00:00", "temperature": 90})
    assert round(pick_tomorrow(fc, TOMORROW, UTC, "°F"), 1) == 2.8             # (36+32+41+39)/4 = 37 F
    assert pick_tomorrow([], TOMORROW, UTC) is None and pick_tomorrow([{"datetime": "junk"}, "x"], TOMORROW, UTC) is None


def test_tomorrow_uses_local_dates_not_utc():
    tz = timezone(timedelta(hours=11))                       # 2026-11-10T20:00Z is already the 11th there
    fc = [{"datetime": "2026-11-10T20:00:00+00:00", "temperature": 8}, {"datetime": "2026-11-11T20:00:00+00:00", "temperature": 30}]
    assert pick_tomorrow(fc, TOMORROW, tz) == 8


def test_open_meteo_reply():
    data = {"daily": {"time": ["2026-11-10", "2026-11-11"], "temperature_2m_max": [10, 5], "temperature_2m_min": [4, -1]}}
    assert parse_open_meteo(data, TOMORROW) == 2.0
    assert parse_open_meteo({"daily": {"time": []}}, TOMORROW) is None and parse_open_meteo({}, TOMORROW) is None


def _history(slope_kwh=0.8, base=10.0, days=14, temps=None):
    log, usage = TempLog(), {}
    temps = temps or [2 + (i * 3) % 17 for i in range(days)]
    for i, t in enumerate(temps):
        day = (date(2026, 10, 1) + timedelta(days=i)).isoformat()
        for _ in range(400):
            log.add(day, t)
        usage[day] = {"load": [(base + slope_kwh * degree_days(t)) / 48] * 48}
    return log, usage


def test_the_model_learns_how_much_more_a_cold_day_uses():
    log, usage = _history()
    m = ColdModel()
    m.fit(log, usage, today="2026-12-31")
    assert m.days == 14 and m.k is not None and abs(m.k - 800) < 5                # 0.8 kWh per degree-day


def test_a_day_seen_only_in_part_is_not_used():
    log, usage = _history()
    first = sorted(usage)[0]
    usage[first] = {"load": [0.0] * 30 + [0.5] * 18}                  # HomePower started late that day
    m = ColdModel()
    m.fit(log, usage, "2026-12-31")
    assert m.days == 13
    short = TempLog()
    for _ in range(50):
        short.add("2026-10-01", 5.0)
    assert short.mean("2026-10-01") is None                           # minutes of readings are not a day's temperature


def test_the_model_refuses_to_guess_without_a_real_link():
    log, usage = _history(slope_kwh=0.0)
    m = ColdModel()
    m.fit(log, usage, "2026-12-31")
    assert m.k is None                                                            # use does not depend on temperature
    log, usage = _history(days=4)
    m.fit(log, usage, "2026-12-31")
    assert m.k is None and m.days == 4                                            # too few days
    log, usage = _history(temps=[10, 10.5, 10, 9.5, 10, 10, 10.2, 10])
    m.fit(log, usage, "2026-12-31")
    assert m.k is None                                                            # every day the same temperature: nothing to learn
    assert ColdModel(m.dump()).days == m.days


def test_a_link_seen_by_chance_or_from_a_few_odd_days_is_not_believed():
    """#881: seven days with a link of 0.6 say nothing yet, nor do ten early days counted another way."""
    import random
    r, found, slopes = random.Random(4), 0, []
    for _ in range(200):
        temps = [r.uniform(0, 12) for _ in range(7)]
        log, usage = _history(temps=temps, slope_kwh=0.0)
        for rec in usage.values():
            rec["load"] = [x + r.gauss(0, 2) / 48 for x in rec["load"]]
        m = ColdModel()
        m.fit(log, usage, "2026-12-31")
        found += m.k is not None
    assert found <= 12, found                                                     # (41 before)

    def with_car(slope):            # 24 kWh more on the three coldest of 30 days: a car charged
        temps = [r.uniform(0, 12) for _ in range(30)]
        log, usage = _history(temps=temps, slope_kwh=slope)
        cold = sorted(range(30), key=temps.__getitem__)[:3]
        for i, day in enumerate(sorted(usage)):
            usage[day]["load"] = [x + r.gauss(0, 1) / 48 + (0.5 if i in cold else 0) for x in usage[day]["load"]]
        m = ColdModel()
        m.fit(log, usage, "2026-12-31")
        return m.k
    none = [with_car(0.0) for _ in range(40)]                                         # (93 in 100 by the amounts alone, of 1.2 kWh each)
    assert sum(k is not None for k in none) <= 12 and all(k is None or k < 600 for k in none)
    assert all(k is not None and 600 < k < 1300 for k in [with_car(0.8) for _ in range(40)])


def test_extra_use_only_when_tomorrow_is_colder_than_lately_and_the_boost_is_capped():
    log, _ = _history(temps=[8] * 10)
    recent = recent_degree_days(log, "2026-12-31")
    assert recent == 10
    assert cold_extra_wh(800, 0, recent) == 800 * 8                               # 0 degrees vs 8 lately: 8 more degree-days
    assert cold_extra_wh(800, 12, recent) == 0                                    # warmer: never negative
    assert cold_extra_wh(None, 0, recent) == 0 and cold_extra_wh(800, None, recent) == 0 and cold_extra_wh(800, 0, None) == 0
    assert boost_points(6400, 10000) == 25 and boost_points(2000, 10000) == 20 and boost_points(0, 10000) == 0
    assert boost_points(1000, 10000, given=0.8) == 12 and boost_points(6400, 10000, given=0.8) == 25                    # (#877)


# ------------------------------------------------------------------ the goal target
def _run(goal, extra_wh, note="-2 C forecast vs about 8 C lately", given=None, use=3000.0, **kw):
    from hp.core.engine import DevIn, Settings, World, compute
    from hp.core.models import Actual, Capabilities, DeviceConfig, Mode
    from hp.core.rates import RateTable
    cfg = DeviceConfig("a", "a", "x", Capabilities(10000, 3000, 3000, 10), extra={"control_enabled": True})
    rates = RateTable([], 0.30, 0.07, time(0), time(5))
    w = World(now=datetime(2026, 11, 11, 0, 30, tzinfo=UTC), devices=[DevIn(cfg, Actual(online=True, soc=50, power_w=0, mode=Mode.AUTO))],
              settings=Settings(import_limit_w=None, **kw), goals=[goal], rates=rates, cold_extra_wh=extra_wh, cold_note=note, given=given or {},
              usage_wh=lambda t, h: use)
    return compute(w)


def test_a_cold_day_raises_a_fixed_goal_target_and_says_why():
    r = _run(Goal("g", frozenset(), 70, time(7)), 2000)                           # 2 kWh of 10 kWh = 20 points
    assert r.wants["a"].target_soc == 90 and any("raised to 90%" in n and "-2 C" in n for n in r.notes)
    assert _run(Goal("g", frozenset(), 70, time(7)), 0).wants["a"].target_soc == 70
    assert _run(Goal("g", frozenset(), 70, time(7)), 9000).wants["a"].target_soc == 95        # at most 25 points


def test_a_target_allows_for_what_the_batteries_lose_giving_it_back():
    """#877: 80 % of what is stored comes out: 2 kWh more use is 25 points, not 20, and the usual use needs as much more."""
    assert _run(Goal("g", frozenset(), 60, time(7)), 2000, given={"a": 0.8}).wants["a"].target_soc == 85
    auto = Goal("g", frozenset(), 100, time(7), auto_target=True)
    whole, lossy = (_run(auto, 0, given=given, use=5500.0).wants["a"].target_soc for given in ({}, {"a": 0.8}))
    assert abs((lossy - 10) - (whole - 10) / 0.8) <= 1.5, (whole, lossy)


def test_a_usual_use_that_follows_the_temperature_is_not_raised_again():
    """#288: an auto target's use already moved for the cold, so the raise is not added on top; a fixed goal still gets it."""
    auto = Goal("g", frozenset(), 100, time(7), auto_target=True)
    assert any("for the cold" in n for n in _run(auto, 2000).notes)
    assert not any("for the cold" in n for n in _run(auto, 2000, temp_load=True).notes)
    assert _run(Goal("g", frozenset(), 70, time(7)), 2000, temp_load=True).wants["a"].target_soc == 90


def test_an_auto_target_is_never_pushed_above_the_target_the_user_set():
    r = _run(Goal("g", frozenset(), 80, time(7), auto_target=True), 6000)
    assert r.wants["a"].target_soc <= 80


# ------------------------------------------------------------------ the coordinator's sources, in order
from test_coordinator_logic import bare  # noqa: E402  (also puts a stand-in for Home Assistant in place)


def _weather_coord(**settings):
    c = bare()
    base = dict(weather_boost=True, weather_entity="", temp_sensor_entity="", forecast_temp_entity="", weather_online=False, temp_load=False)
    c.settings = types.SimpleNamespace(**{**base, **settings})
    c.temp_log, c.cold_model, c.weather = TempLog(), ColdModel(), {}
    c.usage = types.SimpleNamespace(days={})
    c._weather_at, c._weather_busy = -1e9, False
    c._away_long, c._event_state = (lambda now: False), {}
    states = {}
    c.hass = types.SimpleNamespace(
        states=types.SimpleNamespace(get=lambda e: states.get(e)),
        config=types.SimpleNamespace(latitude=51.4567, longitude=-0.1234, units=types.SimpleNamespace(temperature_unit="°C")),
        services=types.SimpleNamespace())
    return c, states


def test_the_weather_entity_comes_first_then_the_sensor_then_open_meteo_only_if_switched_on():
    async def go():
        tomorrow = date(2026, 3, 2)                                   # the stubbed "now" is 2026-03-01
        c, states = _weather_coord(weather_entity="weather.home", forecast_temp_entity="sensor.tmrw")

        async def svc(domain, name, data, blocking=False, return_response=False):
            assert (domain, name) == ("weather", "get_forecasts")
            return {"weather.home": {"forecast": [{"datetime": "2026-03-02T00:00:00+00:00", "temperature": 2, "templow": -4}]}}
        c.hass.services.async_call = svc
        assert await c._tomorrow_temp(tomorrow) == (-1.0, "weather entity (daily)")

        async def broken(*a, **k):
            raise RuntimeError("no such forecast")
        c.hass.services.async_call = broken
        states["sensor.tmrw"] = types.SimpleNamespace(state="3.5", attributes={"unit_of_measurement": "°C"})
        assert await c._tomorrow_temp(tomorrow) == (3.5, "forecast sensor")

        c2, _ = _weather_coord()
        urls = []

        async def fetch(url):
            urls.append(url)
            return {"daily": {"time": ["2026-03-02"], "temperature_2m_max": [6], "temperature_2m_min": [0]}}
        c2._fetch_json = fetch
        assert await c2._tomorrow_temp(tomorrow) == (None, "") and urls == []        # off by default: nothing is sent anywhere
        c3, _ = _weather_coord(weather_online=True)
        c3._fetch_json = fetch
        assert await c3._tomorrow_temp(tomorrow) == (3.0, "Open-Meteo")
        assert "latitude=51.5&longitude=-0.1" in urls[0]                              # location rounded to about 10 km
    asyncio.run(go())


def test_the_status_says_what_is_missing():
    async def go():
        c, states = _weather_coord(weather_entity="weather.home")

        async def svc(*a, **k):
            return {"weather.home": {"forecast": [{"datetime": "2026-03-02T00:00:00+00:00", "temperature": -3, "templow": -3}]}}
        c.hass.services.async_call = svc
        await c._refresh_weather()
        assert c.weather["tomorrow_c"] == -3.0 and "still learning" in c.weather["status"] and c.weather["extra_wh"] == 0
        # one read that gives nothing does not lose it for an hour (#851): it stands, and is asked for again in minutes
        async def nothing(*a, **k):
            return {}
        c.hass.services.async_call = nothing
        c._weather_at -= 3601
        await c._refresh_weather()
        assert c.weather["tomorrow_c"] == -3.0 and "still learning" in c.weather["status"]
        c.weather = {}
        await c._refresh_weather()
        assert c.weather == {}                               # (not every cycle)
        c._weather_at -= 301
        await c._refresh_weather()
        assert c.weather["tomorrow_c"] == -3.0
        c._temp_last, c._weather_at = None, -1e9             # nothing known: said so
        await c._refresh_weather()
        assert c.weather["tomorrow_c"] is None and "no forecast temperature" in c.weather["status"]
        # a fortnight of days and no link in them: that is said, not that it is still learning (#881)
        c.temp_log, c.usage.days = _history(slope_kwh=0.0)
        for i, rec in enumerate(c.usage.days.values()):
            rec["load"] = [x + 0.01 * (i % 2) for x in rec["load"]]
        c.hass.services.async_call, c._weather_at = svc, -1e9
        real_fit = c.cold_model.fit
        c.cold_model.fit = lambda log, usage, today: real_fit(log, usage, "2026-12-31")       # (the stubbed today is before them)
        await c._refresh_weather()
        assert "no clear link" in c.weather["status"] and "14 days" in c.weather["status"] and c.weather["extra_wh"] == 0, c.weather
        c2, _ = _weather_coord(weather_boost=False, weather_entity="weather.home")
        await c2._refresh_weather()
        assert c2.weather["status"] == "off"
        # the usual use following the temperature (#288) reads tomorrow's temperature even with the raise off
        c3, _ = _weather_coord(weather_boost=False, temp_load=True, weather_entity="weather.home")
        c3.hass.services.async_call = svc
        await c3._refresh_weather()
        assert c3.weather["tomorrow_c"] == -3.0 and c3.weather["day_delta_wh"] is None
    asyncio.run(go())


def test_outdoor_temperature_is_logged_in_celsius_from_a_sensor_or_the_weather_entity():
    c, states = _weather_coord(temp_sensor_entity="sensor.out")
    states["sensor.out"] = types.SimpleNamespace(state="41", attributes={"unit_of_measurement": "°F"})
    c._observe_temp(datetime(2026, 3, 1, 12, 0, tzinfo=UTC))
    assert round(c.temp_log.days["2026-03-01"][0], 1) == 5.0
    c2, st2 = _weather_coord(weather_entity="weather.home")
    st2["weather.home"] = types.SimpleNamespace(state="sunny", attributes={"temperature": 7, "temperature_unit": "°C"})
    c2._observe_temp(datetime(2026, 3, 1, 12, 0, tzinfo=UTC))
    assert c2.temp_log.days["2026-03-01"] == [7.0, 1.0]


def test_days_away_say_nothing_of_how_the_cold_affects_the_use():
    """#1341: a fortnight of an empty house in the cold, and the link between the cold and the use was gone for weeks."""
    c, states = _weather_coord(temp_sensor_entity="sensor.out")
    states["sensor.out"] = types.SimpleNamespace(state="2", attributes={"unit_of_measurement": "°C"})
    at = lambda day: datetime(2026, 3, day, 12, 0, tzinfo=UTC)
    for day in (1, 2, 3):
        c._observe_temp(at(day))
    c._away_long, c._event_state = (lambda now: True), {"away_since": "2026-03-02T09:00:00+00:00"}      # (known to be long only a day later)
    c._observe_temp(at(3))
    assert list(c.temp_log.days) == ["2026-03-01"]
    c._event_state = {}
    c.temp_log.add("2026-03-04", 2.0)
    c._observe_temp(at(4))
    assert list(c.temp_log.days) == ["2026-03-01"]
    c._away_long = lambda now: False
    c._observe_temp(at(5))
    assert list(c.temp_log.days) == ["2026-03-01", "2026-03-05"]


def test_parsers_survive_junk_replies():
    from datetime import date
    from hp.core.weather import parse_open_meteo, pick_tomorrow
    d = date(2026, 11, 18)
    for junk in (None, 0, "x", [], {}, {"daily": None}, {"daily": {"time": 0}}, {"daily": {"time": "x", "temperature_2m_max": 5}}, {"daily": []}):
        assert parse_open_meteo(junk, d) is None
    for junk in (None, 0, "x", {}, True, 3.5):
        assert pick_tomorrow(junk, d, None) is None


def test_day_delta_and_temp_adjusted():
    """The usual use follows tomorrow's temperature, either way (#288)."""
    from core.weather import day_delta_wh, temp_adjusted
    assert day_delta_wh(None, 5, 10) is None and day_delta_wh(500, None, 10) is None and day_delta_wh(500, 5, float("nan")) is None
    assert day_delta_wh(500, 5, 10) == 1500          # 13 degree-days against 10: 3 more
    assert day_delta_wh(500, 15, 10) == -3500        # 3 against 10: 7 fewer
    assert temp_adjusted(None, 100, 12) is None and temp_adjusted(8000, None, 12) == 8000
    assert temp_adjusted(8000, 2400, 12) == 9200 and temp_adjusted(8000, -48000, 12) == 4000


def test_until_midday_the_coming_day_is_today(monkeypatch):
    """#1346: with cheap hours from 00:30 the whole night charge went by the temperature of the day after."""
    from hp import coord_forecast
    clock = [datetime(2026, 3, 1, 23, 30, tzinfo=UTC)]
    monkeypatch.setattr(coord_forecast.dt_util, "now", lambda *a: clock[0])

    async def at(c, now):
        clock[0], c._weather_at = now, -1e9
        await c._refresh_weather()
        return c.weather["tomorrow_c"], c.weather["today"]

    async def go():
        c, states = _weather_coord(weather_entity="weather.home")

        async def svc(*a, **k):
            return {"weather.home": {"forecast": [{"datetime": f"2026-03-0{d}T00:00:00+00:00", "temperature": t, "templow": t} for d, t in ((1, 9), (2, -4), (3, 8))]}}
        c.hass.services.async_call = svc
        got = [await at(c, datetime(2026, 3, d, h, 40, tzinfo=UTC)) for d, h in ((1, 23), (2, 0), (2, 5), (2, 11), (2, 12))]
        assert got == [(-4.0, False), (-4.0, True), (-4.0, True), (-4.0, True), (8.0, False)]
        c.cold_model.fit = lambda *a: None
        c.cold_model.k, c.cold_model.days = 500.0, 20
        for d in range(20, 28):
            c.temp_log.days[f"2026-02-{d}"] = [-80.0, 10.0]
        await at(c, datetime(2026, 3, 2, 4, 0, tzinfo=UTC))
        assert c.weather["status"].startswith("today is not colder")
        await at(c, datetime(2026, 3, 2, 14, 0, tzinfo=UTC))
        assert c.weather["status"].startswith("tomorrow is not colder")
        # a sensor of tomorrow's temperature is on the next day after midnight: what it said before stands
        c2, states = _weather_coord(forecast_temp_entity="sensor.tmrw")
        says = lambda t: states.update({"sensor.tmrw": types.SimpleNamespace(state=str(t), attributes={"unit_of_measurement": "°C"})})
        says(-9)
        assert await at(c2, datetime(2026, 3, 1, 22, 40, tzinfo=UTC)) == (-9.0, False)
        says(-4)
        assert await at(c2, datetime(2026, 3, 1, 23, 40, tzinfo=UTC)) == (-4.0, False)
        says(8)
        assert await at(c2, datetime(2026, 3, 2, 0, 40, tzinfo=UTC)) == (-4.0, True)
        assert await at(c2, datetime(2026, 3, 2, 12, 40, tzinfo=UTC)) == (8.0, False)
        says(6)
        assert await at(c2, datetime(2026, 3, 5, 9, 0, tzinfo=UTC)) == (6.0, True)         # (what it said of another day does not)
        c3, states3 = _weather_coord(forecast_temp_entity="sensor.tmrw")       # (started in the night: the nearest there is)
        states3.update(states)
        assert await at(c3, datetime(2026, 3, 2, 0, 40, tzinfo=UTC)) == (6.0, True)
    asyncio.run(go())
