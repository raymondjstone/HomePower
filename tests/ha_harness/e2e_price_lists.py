"""Price sensors that have only the price now (Home Assistant's own Nord Pool and the like, #811): the list is asked for by the
integration's action, the plan uses it, it is kept when the action fails, and goes when another sensor is chosen."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "tests", "ha_harness")]

import asyncio, json
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from _home import Home, dt_util
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from custom_components.homepower import coord_base as CB, coord_prices as CP


async def main():
    home = Home(); await home.start(batteries=("a",))
    c, hass = home.coord, home.hass
    real_now, clock = dt_util.now(), {"h": 13, "m": 5}
    tz = dt_util.DEFAULT_TIME_ZONE

    def now(*_a):
        return real_now.replace(hour=clock["h"], minute=clock["m"], second=0, microsecond=0)
    CP.dt_util = SimpleNamespace(now=now, utcnow=lambda: now().astimezone(timezone.utc), DEFAULT_TIME_ZONE=tz,
                                 start_of_local_day=dt_util.start_of_local_day)
    reg = {"sensor.np": SimpleNamespace(platform="nordpool", unique_id="SE3-current_price", config_entry_id="np", name=None),
           "sensor.ee": SimpleNamespace(platform="easyenergy", unique_id="x_today_energy_return_current_hour_price", config_entry_id="ee", name=None),
           "sensor.plain": SimpleNamespace(platform="template", unique_id="p", config_entry_id=None, name=None)}
    er.async_get = lambda _h: SimpleNamespace(async_get=reg.get)
    hass.config_entries.async_get_entry = lambda i: SimpleNamespace(options={}, title="Nord Pool") if i == "np" else None
    asked, mode = [], {"fail": False, "late": 0}

    async def nordpool(call):
        asked.append(call.data["date"])
        if mode.get("hang"):
            await asyncio.sleep(3600)
        if mode["fail"]:
            raise ServiceValidationError("connection_error")
        lo = datetime.fromisoformat(call.data["date"]).replace(tzinfo=tz) + timedelta(hours=mode["late"])
        return {"SE3": [{"start": (lo + timedelta(minutes=15 * i)).isoformat(), "end": (lo + timedelta(minutes=15 * i + 15)).isoformat(),
                         "price": 100.0 + i} for i in range(96)]}
    hass.states.async_set("sensor.np", "0.152", {"unit_of_measurement": "SEK/kWh"})
    hass.states.async_set("sensor.ee", "0.05", {"unit_of_measurement": "€/kWh"})
    hass.states.async_set("sensor.plain", "0.3", {"unit_of_measurement": "SEK/kWh"})
    c.apply_settings({"rates_entity": "sensor.np", "export_rates_entity": "sensor.ee"})

    await c._refresh_price_lists()                                    # the integration has not started: no answer, nothing put off
    assert asked == [] and c._price_ask == {} and len(c._rates().slots) == 1
    hass.services.async_register("nordpool", "get_prices_for_date", nordpool, supports_response=SupportsResponse.ONLY)

    async def returns(call):
        if "incl_vat" not in call.data:
            raise ServiceValidationError("incl_vat is required")      # (as until 2026)
        return {"prices": [{"timestamp": str(dt_util.start_of_local_day(real_now) + timedelta(hours=i)), "price": 0.01 * i} for i in range(24)]}
    hass.services.async_register("easyenergy", "get_energy_return_prices", returns, supports_response=SupportsResponse.ONLY)
    await c._refresh_price_lists()
    d = real_now.date()
    assert asked == [d.isoformat(), (d + timedelta(days=1)).isoformat()], asked        # after midday tomorrow's too
    rates, t = c._rates(), now()
    assert len(rates.slots) >= 184 and abs(rates.price_at(t) - 0.152) < 1e-9, (len(rates.slots), rates.price_at(t))
    assert abs(c._price_now(rates, t) - 0.152) < 1e-9 and abs(c._export_table().price_at(t) - 0.13) < 1e-9
    assert next(i for i in c.setup_check() if i["key"] == "prices")["ok"]
    print("listed   :", len(rates.slots), "quarter hours from Nord Pool, exports from easyEnergy")

    await c._refresh_price_lists()
    assert len(asked) == 2                                            # not again within the hour
    mode["fail"] = True
    c._price_ask.clear()
    await c._refresh_price_lists()
    assert len(asked) == 3 and len(c._rates().slots) == len(rates.slots) and c._price_ask["sensor.np"] > 0       # kept
    mode.update(fail=False, hang=True)
    CB.ANSWER_S = 0.05
    c._price_ask.clear()
    await c._refresh_price_lists()                                    # an integration that never answers: given up, asked again later
    assert len(asked) == 4 and not c._prices_busy and len(c._rates().slots) == len(rates.slots)
    mode["hang"], CB.ANSWER_S = False, 60
    hass.states.async_set("sensor.np", "unavailable")
    assert abs(c._price_now(c._rates(), t) - 0.152) < 1e-9            # and while the sensor itself is lost (#800)
    hass.states.async_set("sensor.np", "0.152", {"unit_of_measurement": "SEK/kWh"})
    print("kept     : when the action fails, when the sensor is lost")

    # east of the market's own time its day starts late: the first hour comes from the day before
    mode.update(fail=False, late=1)
    clock.update(h=0, m=10)
    c._price_ask.clear(); c._price_lists.clear(); asked.clear()
    await c._refresh_price_lists()
    assert asked == [d.isoformat(), (d - timedelta(days=1)).isoformat()] and c._rates().price_at(now()) is not None and len(c._rates().slots) >= 92      # (23 hours in March)
    clock.update(h=23, m=59)
    c._price_lists["sensor.np"] = [x for x in c._price_lists["sensor.np"] if x.end <= now().astimezone(timezone.utc)]
    assert len(c._rates().slots) == 1                                 # a list that has run out: the sensor's own price
    print("edges    : a market day that starts later, a list that has run out")

    c._prices_busy = True
    c._price_ask.clear(); asked.clear()
    await c._refresh_price_lists()
    assert asked == []                                                # one at a time
    c._prices_busy = False
    good, er.async_get = er.async_get, lambda _h: None
    await c._refresh_price_lists()                                    # nothing it runs into gets out of it
    er.async_get = good
    assert not c._prices_busy
    c.apply_settings({"rates_entity": "sensor.plain"})
    await c._refresh_price_lists()
    assert asked == [] and c._price_lists == {}                       # another sensor chosen: the lists go
    # a restart (#815): the prices still to come are there before the sensor or its integration is
    c.apply_settings({"rates_entity": "sensor.np"})
    clock.update(h=9, m=0)
    mode.update(late=0)
    await c._refresh_price_lists()
    was = c._rates().price_at(now())
    kept = json.loads(json.dumps(c.advice_dump()))
    assert set(kept["prices"]["lists"]) == set(kept["prices"]["seen"]) == {"sensor.np"} and len(kept["prices"]["lists"]["sensor.np"]) < 96
    c._price_lists, c._prices_seen = {}, {}
    c._init_prices(kept)
    assert len(c._rates().slots) >= 48 and c._rates().price_at(now()) == was          # the sensor is there, its list not yet asked for
    hass.states.async_remove("sensor.np")
    assert len(c._rates().slots) >= 48 and c._rates().price_at(now()) == was          # not even the sensor
    # a sensor with only the price now, in pence: the tariff its history shows is kept too, and its unit
    from custom_components.homepower.core.rates import InferredTariff
    hass.states.async_set("sensor.rate", "28.86", {"unit_of_measurement": "p/kWh"})
    c.apply_settings({"rates_entity": "sensor.rate"})
    c.tariff_bands = {"levels": [{"price": 0.1358, "windows": [["23:30", "07:30"]], "hours": 8.0},
                                 {"price": 0.2886, "windows": [["07:30", "23:30"]], "hours": 16.0}], "varies": False, "entity": "sensor.rate"}
    midnight, day = now().replace(hour=23, minute=45), now()
    c._rates()
    kept = json.loads(json.dumps(c.advice_dump()))
    hass.states.async_remove("sensor.rate")
    clock.update(h=10, m=0)                                           # (the price that held before the restart is over)
    for bands, prices in ((kept, (0.1358, 0.2886)), ({}, (None, None))):
        c.tariff_bands = None
        c._init_prices(bands)
        got = tuple(None if (p := c._price_now(c._rates(), t)) is None else round(p, 4) for t in (midnight, day))
        assert got == prices, got
    c.apply_settings({"rates_entity": "sensor.rate", "offpeak_auto": True})      # the hours learned (Settings: from the price history)
    c._tariff, c._tariff_key = InferredTariff(time(0, 30), time(5, 30), 7.0, 28.0, 3.0), ("sensor.rate", True)
    kept = json.loads(json.dumps(c.advice_dump()))
    was, c._tariff, c._tariff_key = c._tariff, None, None
    c._init_prices(kept)
    await c._refresh_tariff()                                         # (the sensor is not there yet)
    assert c._tariff == was and c._tariff_key == ("sensor.rate", True) and c._tariff_checked < 0
    c._tariff = c._tariff_key = None
    for bad in ({}, {"prices": 3}, {"prices": {"lists": [], "seen": {"a": 1}, "bands": 5, "learned": {"entity": "e", "tariff": [1]}}}):
        c._init_prices(bad)
        assert (c._price_lists, c._prices_seen, c.tariff_bands, c._tariff) == ({}, {}, None, None), bad
    # the first decisions wait for the answers, though not for long
    from custom_components.homepower import coordinator as CO
    c.apply_settings({"rates_entity": "sensor.np"})
    hass.states.async_set("sensor.np", "0.152", {"unit_of_measurement": "SEK/kWh"})
    seen, slow = [], {"s": 0.3}

    async def nordpool_slow(call):
        await asyncio.sleep(slow["s"])
        return await nordpool(call)
    hass.services.async_register("nordpool", "get_prices_for_date", nordpool_slow, supports_response=SupportsResponse.ONLY)
    plan, c._day_plan = c._day_plan, lambda rates, *a: seen.append(len(rates.slots)) and None
    for took, limit, started, want in ((0.3, 10, False, 96), (0.6, 0.2, False, 1), (0.6, 10, True, 1)):
        c._init_prices({})
        c._price_ask.clear()
        slow["s"], CO.FIRST_WAIT_S, c._started = took, limit, started
        await c.async_refresh()
        assert (seen[-1] == want) if want == 1 else seen[-1] > 48, (took, limit, started, seen)
        await asyncio.sleep(0.9)
    c._day_plan = plan
    # a battery deleted meanwhile
    c._init_prices({})
    c._price_ask.clear()
    slow["s"], CO.FIRST_WAIT_S, c._started = 0.5, 10, False
    cycle = asyncio.ensure_future(c.async_refresh())
    while not c._prices_busy:
        await asyncio.sleep(0.01)
    c.adapters = [x for x in c.adapters if x.config.device_id != "a"]
    del c._snap.devices["a"]
    await cycle
    assert c.last_update_success and c._started, c.last_exception
    print("restart  : the prices known before it are used until the sensor is back")
    print("other    : a plain sensor is left alone, the lists go")
    print("E2E_PRICE_LISTS OK")
    os._exit(0)


asyncio.run(main())
