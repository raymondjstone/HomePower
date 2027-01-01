"""Where the figures come from (prices, forecast, grid, loads, weather) when they are missing or odd, and the messages sent."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
from datetime import datetime, time, timedelta
from types import SimpleNamespace
from homeassistant.util import dt as dt_util
from custom_components.homepower.core.models import Actual, Capabilities, DeviceConfig
from custom_components.homepower.core.rates import InferredTariff


def put(h, entity, state, **attrs):
    h.hass.states.async_set(entity, state, attrs)


async def prices(h):
    coord = h.coord
    now = dt_util.now()
    coord.apply_settings({"rates_entity": "sensor.price"})
    put(h, "sensor.price", "0.25")                                  # a plain price sensor: its state is the price now
    assert coord._rates().price_at(now) == 0.25
    put(h, "sensor.price", "unknown")
    assert coord._rates().price_at(now) == 0.25                     # dropped out: the price of this half-hour still holds (#800)
    coord._prices_seen.clear()
    assert coord._rates() is None
    coord.apply_settings({"offpeak_extra": "13:00-15:00, 22:00-23:00", "price_peak": 0.3, "price_offpeak": 0.1})
    assert coord._rates().windows[0] == (time(13), time(15)) and len(coord._rates().windows) == 2

    # a third, peak rate in its hours (#421): priced, shown, in the ready-made comparison line; export follows the same hours
    coord.apply_settings({"price_peak": 0.3, "price_offpeak": 0.18, "offpeak_start": "02:00", "offpeak_end": "05:00", "offpeak_auto": False,
                          "price_dear": 0.42, "dear_windows": "16:00-19:00", "export_price": 0.15, "export_price_dear": 0.3})
    t, local = coord._rates(), dt_util.now().astimezone(dt_util.DEFAULT_TIME_ZONE)
    at5 = local.replace(hour=17, minute=0, second=0, microsecond=0)
    assert t.price_at(at5) == 0.42 and t.dear_windows == [(time(16), time(19))] and coord._export_price_now(t, at5) == 0.3
    v = coord.view()["dear"]
    assert v["hours"] == ["16:00-19:00"] and v["price"] == 0.42 and ("until" in v) == v["now"], v
    assert "dear=0.42; dear_window=16:00-19:00" in coord._tariff_lines(t).split("\n")[0], coord._tariff_lines(t)
    coord.apply_settings({"price_dear": 0.42, "dear_windows": "16:00-19:00"})         # the peak rate on its own: a table still
    assert coord._rates().price_at(at5) == 0.42 and coord._rates().price_at(at5.replace(hour=12)) is None
    coord.apply_settings({"dear_windows": "16:00-19:00"})                             # the hours alone, nothing to price: no table
    assert coord._rates() is None and coord.view()["dear"] is None
    coord.apply_settings({"rates_entity": "sensor.price", "offpeak_auto": True})
    coord._tariff = InferredTariff(time(0, 30), time(5, 30), 0.07, 0.28, 3.0)
    t = coord._rates()
    assert (t.offpeak, t.peak) == (0.07, 0.28) and t.windows == [(time(0, 30), time(5))], t.windows

    # export prices: a plain sensor, a nonsense one, and none
    coord.apply_settings({"export_rates_entity": "sensor.export"})
    put(h, "sensor.export", "0.15")
    assert coord._export_table().price_at(now) == 0.15
    put(h, "sensor.export", "85", unit_of_measurement="EUR/MWh")            # a price per MWh: per kWh, a thousandth of it
    assert abs(coord._export_table().price_at(now) - 0.085) < 1e-9
    coord.apply_settings({"export_rates_entity": "sensor.export", "rates_entity": "sensor.mwh"})
    put(h, "sensor.mwh", "120", unit_of_measurement="EUR / MWh")
    assert abs(coord._base_rates().price_at(now) - 0.12) < 1e-9 and coord._unit(coord._base_rates()) == "main"
    put(h, "sensor.mwh", "4.5", unit_of_measurement="p/kWh")               # 4.5p in a cheap hour: its unit says pence, not £4.50
    assert coord._unit(coord._base_rates()) == "pence"
    coord.apply_settings({"rates_entity": "sensor.mwh"})
    put(h, "sensor.mwh", "4.5")                                             # no unit: the figures decide, as before
    assert coord._unit(coord._base_rates()) == "main"
    coord.apply_settings({"export_rates_entity": "sensor.export"})
    put(h, "sensor.export", "n/a")
    assert coord._export_table() is None
    assert coord._export_better(None, now) is False and coord._export_keep_pct(None, now) == 0 and coord._cycling("a", None, now) is None

    # the cheap hours learned from the recorder's history
    from homeassistant.components import recorder
    from homeassistant.components.recorder import history

    class Instance:
        async def async_add_executor_job(self, fn):
            return fn()

    base = dt_util.utcnow() - timedelta(days=4)
    samples = []
    for d in range(4):
        for hour, price in ((0, 0.28), (1, 0.07), (5, 0.28)):
            samples.append(SimpleNamespace(state=str(price), last_changed=base.replace(hour=hour, minute=0) + timedelta(days=d)))
    samples.append(SimpleNamespace(state="unavailable", last_changed=base))
    real = recorder.get_instance, history.get_significant_states
    recorder.get_instance = lambda hass: Instance()
    history.get_significant_states = lambda *a, **kw: {"sensor.price": sorted(samples, key=lambda s: s.last_changed)}
    coord.apply_settings({"rates_entity": "sensor.price", "offpeak_auto": True})
    coord._tariff, coord._tariff_key = None, None
    await coord._refresh_tariff()
    assert coord._tariff is not None and coord.history_window() is not None, coord._tariff
    await coord._refresh_tariff()                                   # not again for a few hours
    put(h, "sensor.price", "280", unit_of_measurement="GBP/MWh")    # the same history from a sensor giving prices per MWh
    samples[:] = [SimpleNamespace(state=str(float(s.state) * 1000), last_changed=s.last_changed) for s in samples if s.state != "unavailable"]
    was, coord._tariff_key = coord._tariff, None
    await coord._refresh_tariff()
    assert coord._tariff is not None and abs(coord._tariff.offpeak - was.offpeak) < 1e-9, (coord._tariff, was)
    h.hass.states.async_remove("sensor.price")                      # a start before the sensor is there (#815): its unit is not known yet
    await coord._refresh_tariff()
    assert coord._tariff is not None                                # the same sensor: what was learned stands
    coord._tariff_key = None
    await coord._refresh_tariff()
    assert coord._tariff is None and coord._tariff_key is None      # nothing learned from figures in an unknown unit ...
    put(h, "sensor.price", "280", unit_of_measurement="GBP/MWh")
    await coord._refresh_tariff()
    assert coord._tariff is not None and abs(coord._tariff.offpeak - was.offpeak) < 1e-9      # ... but as soon as it is there

    def broken(*a, **kw):
        raise OSError("recorder")

    history.get_significant_states = broken
    kept, coord._tariff_key = coord._tariff, None
    await coord._refresh_tariff()
    assert coord._tariff == kept                                    # the last answer stands

    # the tariff's levels and times for the IHD tab (#280): a week of an Economy 7 price in pence, with a gap
    from homeassistant.util import dt as _dt
    tz = _dt.DEFAULT_TIME_ZONE
    e7 = []
    for d in range(8, 0, -1):
        day = (_dt.now() - timedelta(days=d)).date()
        e7 += [SimpleNamespace(state="13.58", last_changed=datetime.combine(day, time(23, 32), tz)),
               SimpleNamespace(state="28.86", last_changed=datetime.combine(day + timedelta(days=1), time(7, 31), tz)),
               SimpleNamespace(state="unavailable", last_changed=datetime.combine(day + timedelta(days=1), time(12, 0), tz)),
               SimpleNamespace(state="28.86", last_changed=datetime.combine(day + timedelta(days=1), time(12, 1), tz))]
    history.get_significant_states = lambda *a, **kw: {"sensor.p": sorted(e7, key=lambda s: s.last_changed)}
    coord.apply_settings({"rates_entity": "sensor.p", "offpeak_auto": False})
    put(h, "sensor.p", "28.86", unit_of_measurement="p/kWh")
    await coord._refresh_bands()
    tb = coord.tariff_bands
    assert tb is not None and tb["entity"] == "sensor.p" and [(lv["price"], lv["windows"]) for lv in tb["levels"]] == [
        (0.1358, [["23:30", "07:30"]]), (0.2886, [["07:30", "23:30"]])], tb
    assert coord.view()["tariff_bands"] == tb
    history.get_significant_states = broken
    await coord._refresh_bands()                                    # not again within the hour
    h.hass.states.async_remove("sensor.p")
    coord._bands_at = -1e18
    await coord._refresh_bands()
    assert coord.tariff_bands == tb and coord._bands_at == -1e18    # the sensor is not there: asked again as soon as it is
    put(h, "sensor.p", "28.86", unit_of_measurement="p/kWh")
    coord._bands_at = -1e18
    await coord._refresh_bands()
    assert coord.tariff_bands == tb                                 # the recorder failing: what was shown stays
    history.get_significant_states = lambda *a, **kw: {}
    coord._bands_at = -1e18
    await coord._refresh_bands()
    assert coord.tariff_bands is None                               # no history: nothing to show
    coord.apply_settings({})
    await coord._refresh_bands()
    assert coord.tariff_bands is None                               # no price sensor
    recorder.get_instance, history.get_significant_states = real
    coord.apply_settings({})
    await coord._refresh_tariff()
    assert coord._tariff is None
    print("prices   : plain sensors, extra windows, history")


async def figures(h):
    coord = h.coord
    now = dt_util.now()
    today, tomorrow = now.date().isoformat(), (now.date() + timedelta(days=1)).isoformat()

    # solar forecast: from a sensor in Wh, from hourly profiles, and broken
    put(h, "sensor.fc", "12000", unit_of_measurement="Wh")
    coord.apply_settings({"forecast_entity": "sensor.fc"})
    assert coord._forecast_kwh() == 12.0 and coord._kwh("sensor.fc") == 12.0 and coord._kwh("sensor.none") is None
    coord.apply_settings({})
    coord.manager.forecast_days.clear()
    coord.solar_hours = {today: [0.0] * 8 + [0.5] * 8 + [0.0] * 8}
    coord._note_solar(now)
    assert coord.solar_view(now)["today_kwh"] == 4.0
    coord.solar_hours = {}
    coord.manager.forecast_days.clear()
    assert coord.solar_view(now) is None
    real = coord._solar_view
    coord._solar_view = lambda n: 1 / 0
    assert coord.solar_view(now) is None                            # never breaks the live view
    coord._solar_view = real
    coord.apply_settings({"forecast_reserve_kwh": 5, "forecast_reserve_pct": 40})
    coord.manager.forecast_days.update({today: 1.0, tomorrow: 1.0})
    assert coord._forecast_floor(now.replace(hour=9)) == 40 and coord.forecast_floor["active"]      # before midday: today counts
    assert coord._coming_solar_day(now.replace(hour=1)) == today and coord._coming_solar_day(now.replace(hour=20)) == tomorrow

    # temperature: weather entity, then sensor, then (only if on) the online service
    put(h, "weather.home", "cloudy", temperature="not a number")
    assert coord._state_temp("weather.home") is None
    put(h, "sensor.tomorrow_temp", "3.25", unit_of_measurement="°C")
    coord.apply_settings({"weather_boost": True, "weather_entity": "weather.home", "forecast_temp_entity": "sensor.tomorrow_temp"})
    day = (now + timedelta(days=1)).date()
    assert await coord._tomorrow_temp(day) == (3.2, "forecast sensor")      # the weather service does not exist here
    coord.apply_settings({"weather_boost": True, "weather_online": True})

    async def fetch(url):
        return {"daily": {"time": [day.isoformat()], "temperature_2m_max": [6.0], "temperature_2m_min": [2.0]}}

    coord._fetch_json = fetch
    assert await coord._tomorrow_temp(day) == (4.0, "Open-Meteo")

    async def offline(url):
        raise OSError("no internet")

    coord._fetch_json = offline
    assert await coord._tomorrow_temp(day) == (None, "")
    statuses = []
    for k, tomorrow_c in ((None, None), (None, 2.0), (800.0, 25.0), (800.0, -5.0)):
        async def temp(d, value=tomorrow_c):
            return value, "x"

        coord._tomorrow_temp = temp
        coord.cold_model.fit = lambda *a, k=k: setattr(coord.cold_model, "k", k)
        coord.temp_log.add((now - timedelta(days=1)).strftime("%Y-%m-%d"), 8.0)
        coord._weather_at = -1e9
        await coord._refresh_weather()
        statuses.append(coord.weather["status"].split(":")[0])
    assert statuses[0] == "no forecast temperature" and statuses[1].startswith("still learning"), statuses
    # each setting that the weather reads are for is used at the next cycle (#1328); another one leaves them be
    for key, value, advice, cold in (
            ("outage_calendar", "calendar.cuts", 1, 0), ("storm_number_entity", "sensor.wind", 1, 0), ("storm_above", 55, 1, 0),
            ("frost_below_c", 2, 1, 0), ("frost_entity", "sensor.low", 1, 0), ("setup_hints", True, 1, 0), ("weather_entity", "weather.home", 1, 1),
            ("weather_boost", 20, 0, 1), ("temp_load", True, 0, 1), ("temp_sensor_entity", "sensor.t", 0, 1),
            ("forecast_temp_entity", "sensor.f", 0, 1), ("weather_online", True, 0, 1), ("import_limit_w", 4000, 0, 0)):
        coord.apply_settings({})
        coord._advice_weather_at = coord._weather_at = 5.0
        coord.apply_settings({key: value})
        assert (coord._advice_weather_at < 0, coord._weather_at < 0) == (bool(advice), bool(cold)), key
    coord.apply_settings({"temp_sensor_entity": "sensor.tomorrow_temp"})      # (read at once, not in an hour, #1328)
    await coord._refresh_weather()
    assert coord.weather["status"] == "off"

    async def explode(d):
        raise RuntimeError("x")

    coord._tomorrow_temp = explode
    coord.apply_settings({"weather_boost": True})
    coord._weather_at = -1e9
    await coord._refresh_weather()                                  # weather is an extra: nothing is raised
    assert not coord._weather_busy

    # load rules and the grid meter
    put(h, "sensor.ev", "unavailable", unit_of_measurement="kW")
    put(h, "binary_sensor.heat", "on")
    coord.apply_settings({"load_rules": [{"entity": "sensor.ev", "above_w": 1000, "block": "charge"},
                                         {"entity": "binary_sensor.heat", "block": "both"},
                                         {"entity": "sensor.gone", "block": "charge"}]})
    assert coord._load_blocks() == {"charge", "discharge"}
    # a busy load whose sensor drops out is still busy for ten minutes (#799); one seen idle, or never seen busy, is not
    from custom_components.homepower import coord_inputs as LI
    heat, ev = "binary_sensor.heat", "sensor.ev"

    def blocks(entity, state):
        put(h, entity, state, unit_of_measurement="kW") if entity == ev else put(h, entity, state)
        return coord._load_blocks()
    assert blocks(heat, "off") == set() and blocks(heat, "unavailable") == set() and blocks(ev, "7.2") == {"charge"}
    assert blocks(ev, "unavailable") == blocks(ev, "unknown") == blocks(ev, "nan") == {"charge"}
    assert blocks(ev, "0.1") == set() and blocks(ev, "unavailable") == set() and blocks(ev, "7.2") == {"charge"}
    assert blocks(ev, "0.9") == {"charge"} and blocks(ev, "0.7") == set() == blocks(ev, "0.9") and blocks(ev, "7.2")      # (about 1 kW: #843)
    h.hass.states.async_remove(ev)
    assert coord._load_blocks() == {"charge"}
    # Home Assistant restarts while the car charges, and its charger loads later than HomePower: still busy (#852)
    from custom_components.homepower.coordinator import HomePowerCoordinator
    h.mgr.advice_data = coord.advice_dump()
    again = HomePowerCoordinator(h.hass, h.entry, h.mgr, *h.mgr.build())
    again.apply_settings({"load_rules": [{"entity": ev, "above_w": 1000, "block": "charge"}]})
    assert again._load_blocks() == {"charge"}
    again.apply_settings({"load_rules": [], "ev_protect": True})                 # (found by itself before: not among the sensors now)
    assert again._load_blocks() == {"discharge"}
    again.apply_settings({"load_rules": [{"entity": ev, "above_w": 1000, "block": "charge"}], "ev_protect": True})
    assert again._load_blocks() == {"charge"}
    coord._load_seen = {k: v - LI.LOAD_LOST_S for k, v in coord._load_seen.items()}
    assert coord._load_blocks() == set() and coord._load_seen == {}
    put(h, "sensor.exp", "500", unit_of_measurement="W")
    coord.apply_settings({"grid_export_entity": "sensor.exp"})
    assert coord._meter_w("") == -500 and coord._meter_w("sensor.gone") is None and coord._entity_age("sensor.gone") is None
    put(h, "sensor.imp", "0", unit_of_measurement="W")
    assert coord._meter_w("sensor.imp") == -500
    put(h, "sensor.exp", "unavailable")          # the export half has no reading: 0 W of import alone is not "balanced"
    assert coord._meter_w("sensor.imp") is None
    put(h, "sensor.exp", "500", unit_of_measurement="W")
    assert coord._measures_house(DeviceConfig("x", "X", "k", Capabilities(1, 1, 1), extra={"grid_meter": "no", "house_meter": True})) is False

    # the Hildebrand Glow display, found by itself
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    ents = [SimpleNamespace(platform=None, domain="sensor", disabled_by=None,
                            unique_id=uid, device_id="d", device_class=cls, original_device_class=None, entity_id="sensor." + name)
            for uid, cls, name in (("m-power", "power", "glow_power"), ("m-rate", None, "glow_rate"), ("m_import_today", "energy", "glow_usage"),
                                   ("x9", "energy", "glow_export_today"))]
    ents[-1].translation_key = "export"                              # its daily export counter: never taken as the import
    from custom_components.homepower import coord_inputs as CI
    for e in ents:
        e.platform = CI.GLOW_DOMAIN
    real_er, real_dr = er.async_get, dr.async_get
    er.async_get = lambda hass: SimpleNamespace(entities=SimpleNamespace(values=lambda: ents))
    dr.async_get = lambda hass: SimpleNamespace(async_get=lambda i: SimpleNamespace(name_by_user=None, name="Electricity meter"))
    coord._glow_at = -1e9
    assert coord._glow() == {"power": "sensor.glow_power", "rate": "sensor.glow_rate", "usage": "sensor.glow_usage"}, coord._glow_cache
    er.async_get = lambda hass: 1 / 0
    coord._glow_at = -1e9
    assert coord._glow() == {}
    er.async_get, dr.async_get = real_er, real_dr
    print("figures  : forecast, temperature, loads, meter")


async def messages(h):
    coord = h.coord
    sent = []

    async def notify(key, message, raised):
        sent.append((key, message, raised))

    real_notify, coord._notify = coord._notify, notify
    monday = dt_util.now().replace(hour=9, minute=0)
    monday -= timedelta(days=monday.weekday())
    y = (monday - timedelta(days=1)).strftime("%Y-%m-%d")
    coord.ledger.days[y] = {"charged": 5.0, "discharged": 4.0, "value": 1.2, "cost": 0.4}
    coord.usage.days[y] = {"imp": [0.5] * 48, "exp": [0.25] * 48}
    flag = {"tariff": "Other", "current": "Mine", "months": 3, "saved": 4.5}
    coord.tariff_comparison = lambda days: {"monthly": {"cheaper_than_current": flag}}
    real_eff = coord.health.efficiency
    coord.health.efficiency = lambda did: [((monday - timedelta(days=7)).strftime("%G-W%V"), 88.0)]
    coord.trend.warning = lambda did, today=None: "capacity is falling"
    coord.grid_events.outages_since = lambda *a: (2, 15.0)
    text = coord._weekly_digest(monday)
    for words in ("the batteries saved about", "Imported 24 kWh", "2 grid outages", "88% last week", "capacity is falling", "Other has been cheaper"):
        assert words in text, (words, text)
    coord.health.efficiency = lambda did: [("2020-W01", 20.0)]      # an old week's figure is not repeated every week
    assert "round-trip" not in coord._weekly_digest(monday)
    coord.health.efficiency = real_eff
    coord.daily.self_consumption = lambda d: 70
    coord.daily.cheap_share = lambda d: 60
    day = coord._daily_summary(monday, {"soc": 50, "stored_kwh": 5, "runtime_h": 4})
    for words in ("Yesterday: charged 5.0", "saved about £0.80", "70% of your solar", "60% of grid energy", "lasts about 4 h"):
        assert words in day, (words, day)
    several = coord._daily_summary(monday, {"soc": 50, "stored_kwh": 5, "runtime_h": 4, "total": 3, "online": 3})
    assert "the batteries last about 4 h" in several and "the battery lasts about 4 h" in day, (several, day)
    # ...and the alerts happening now (not a suppressed one) and anything unusual about each battery's day
    did, bname = coord.adapters[0].config.device_id, coord.adapters[0].config.name
    coord.alerts.observe(f"stuck:{did}", True, 0, 0); coord.alerts.observe(f"protect:{did}", True, 0, 0)
    h.mgr.suppressed[f"protect:{did}"] = {"label": "x", "at": "", "until": ""}
    coord.availability.days[did] = {y: {"ok_s": 3000.0, "off_s": 600.0, "drops": 1.0, "longest_s": 600.0, "in_kwh": 3.0, "out_kwh": 0.0}}
    day = coord._daily_summary(monday, {"soc": 50, "stored_kwh": 5, "runtime_h": 4})
    assert f"Alerts now: {bname} - battery not charging." in day and "protection" not in day, day
    assert f"{bname} could be read only 83.3% of the day (1 dropout, the longest 10 min)." in day, day
    for k in (f"stuck:{did}", f"protect:{did}"):
        coord.alerts.forget(k)
    h.mgr.suppressed.clear(); coord.availability.days.pop(did)

    coord.apply_settings({"weekly_digest": True, "daily_summary_time": "09:00", "notify_cheap_soon": True, "cheap_soon_below_pct": 90,
                          "price_peak": 0.3, "price_offpeak": 0.1, "offpeak_start": "09:20", "offpeak_end": "10:00"})
    coord._event_state.clear()
    coord._event_state["tariff_m200001"] = True
    await coord._check_events(monday, 0.0, {}, coord._rates())
    keys = {k.split("_")[0] for k, _, _ in sent}
    assert {"tariff", "event"} <= keys and "tariff_m200001" not in coord._event_state, (keys, sent)
    assert any("Cheap rate starts" in m for _, m, _ in sent), sent
    # a cheap start just after midnight is said once, not again as the day changes (#711)
    coord.apply_settings({"notify_cheap_soon": True, "cheap_soon_below_pct": 90, "price_peak": 0.3, "price_offpeak": 0.1,
                          "offpeak_start": "00:20", "offpeak_end": "05:00"})
    sent.clear()
    for when in (monday.replace(hour=23, minute=55), monday.replace(hour=23, minute=56), (monday + timedelta(days=1)).replace(hour=0, minute=1)):
        await coord._check_events(when, 0.0, {}, coord._rates())
    assert sum("Cheap rate starts at 00:20" in m for _, m, _ in sent) == 1, sent
    coord.apply_settings({"weekly_digest": True, "daily_summary_time": "09:00", "notify_cheap_soon": True, "cheap_soon_below_pct": 90,
                          "price_peak": 0.3, "price_offpeak": 0.1, "offpeak_start": "09:20", "offpeak_end": "10:00"})
    # one battery not reading: said with the level (#552)
    real_comb = coord._combined
    coord._combined = lambda acts: {"soc": 40.0, "stored_kwh": 2.0, "online": 1, "total": 3}
    coord._event_state.clear(); coord._event_state["tariff_m200001"] = True; sent.clear()
    await coord._check_events(monday, 0.0, {}, coord._rates())
    coord._combined = real_comb
    assert any(m.endswith("and the home battery is at 40%; 2 batteries not reading.") for _, m, _ in sent), sent
    coord.tariff_comparison = lambda days: (_ for _ in ()).throw(ValueError("none listed"))
    coord._event_state.clear()
    await coord._check_events(monday, 0.0, {}, None)
    assert "Last 7 days" in coord._weekly_digest(monday)

    # a battery that reports new software: not a second message from the alerts (#449)
    st = coord._snap.devices["a"]
    sent.clear()
    for version in ("1.0", "1.1"):
        st.actual, st.link = Actual(online=True, soc=50, firmware=version), "online"
        await coord._check_alerts(0.0, coord.adapters)
    assert not any("1.1" in m for _, m, _ in sent), sent           # (said once, by the firmware log: e2e_ideas, #449)
    coord._notify = real_notify

    # delivery that fails is swallowed: alerts never stop the control loop
    async def refuse(*a, **kw):
        raise RuntimeError("no service")

    h.hass.services = SimpleNamespace(async_call=refuse, has_service=lambda d, s: True)
    coord.apply_settings({"notify_service": "notify.mobile_app_phone"})
    await coord._notify("k", "m", True)
    coord._event_state.pop("phone_failed", None)

    # ...but a phone that cannot be reached is said, once, on screen (where alerts still arrive), until it works again
    shown, phone_up = [], [False]

    async def some(domain, service, data=None, blocking=False):
        if domain == "notify" and not phone_up[0]:
            raise RuntimeError("Service notify.mobile_app_phone not found")
        shown.append((domain, service, dict(data or {})))
    h.hass.services = SimpleNamespace(async_call=some, has_service=lambda d, s: True)
    await coord._notify("k", "m", True)
    await coord._notify("k2", "m2", True)
    told = [d for dom, s, d in shown if d.get("notification_id") == "homepower_phone_failed" and s == "create"]
    assert len(told) == 1 and "notify.mobile_app_phone" in told[0]["message"] and "not found" in told[0]["message"], shown
    phone_up[0] = True
    await coord._notify("k3", "m3", True)
    assert ("persistent_notification", "dismiss", {"notification_id": "homepower_phone_failed"}) in shown, shown
    assert "phone_failed" not in coord._event_state

    async def screen_down(domain, service, data=None, blocking=False):
        if domain == "persistent_notification":
            raise RuntimeError("no screen")
    h.hass.services = SimpleNamespace(async_call=screen_down, has_service=lambda d, s: True)
    coord._event_state["phone_failed"] = "notify.mobile_app_phone"
    await coord._notify("k4", "m4", True)                         # the phone works again; taking the notice down fails: no matter
    assert "phone_failed" not in coord._event_state
    h.hass.services = SimpleNamespace(async_call=refuse, has_service=lambda d, s: True)

    async def fail(*a, **kw):
        raise RuntimeError("x")

    real_pause, h.mgr.set_paused = h.mgr.set_paused, fail
    from custom_components.homepower.coord_base import ACTION_PAUSE
    await coord._on_action(SimpleNamespace(data={"action": ACTION_PAUSE}))
    h.mgr.set_paused = real_pause

    # the cover left, said with a grid-outage alert
    coord.readiness = lambda: {"hours": 72.0, "capped": True, "basis": "usual use"}
    assert "more than 72 h" in coord._cover_text() and coord._cover_text().endswith("ignoring solar.")
    # a plug-in battery counted: the figure says what it assumes (#609)
    coord.readiness = lambda: {"hours": 3.0, "capped": False, "basis": "usual use", "assumes_house": True}
    assert coord._cover_text().endswith("ignoring solar, assuming the batteries can power the house in a power cut "
                                        "(a plug-in battery powers only its backup sockets)."), coord._cover_text()
    coord.readiness = lambda: None
    assert coord._cover_text() == ""
    try:
        coord.whatif(30, {}, {})
    except ValueError as err:
        assert str(err), err
    else:
        raise AssertionError("what-if with no history")
    print("messages : digests, heads-ups, failed delivery")


async def main():
    for part in (prices, figures, messages):
        h = await _home.Home().start()
        await part(h)
        await h.stop()
    print("E2E INPUTS OK")


asyncio.run(main())
