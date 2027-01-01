"""The optional advice and extras (#256-#263) against real Home Assistant: each off by default and changing nothing, then
switched on: losses, standard-rate import and its message, the overnight charge sized to the next day, the always-on load
and its sensor, setup hints offered as one setting each, backup mode from a number, an appliance's runs and its own delay
start, the frost reserve, and the advice kept over a restart."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile
from datetime import datetime, time, timedelta
from dataclasses import replace
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower import websocket_api as H
from custom_components.homepower import coord_advice as CA
from custom_components.homepower.core.advice import HouseNights
from custom_components.homepower.core.models import Actual, Desired, Mode
from custom_components.homepower.core.reconcile import Decision
from custom_components.homepower.core.rates import RateTable, Slot
from custom_components.homepower.sensor import UnmeteredLoad


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    opts = {}

    def save(**kw):
        opts.update(kw)
        coord.apply_settings(dict(opts))
    installed = {"forecast_solar"}
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_update_entry=lambda e, options=None, **kw: save(**(options or {})) or True,
                                          async_entries=lambda d=None: [entry] if d in (None, "homepower") else ([object()] if d in installed else []))
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    cmds = hass.data["websocket_api"]
    out, n = {}, [0]

    class Conn:
        user = SimpleNamespace(is_admin=True)
        def __init__(self): self.subscriptions = {}
        def send_result(self, i, result=None): out["r"] = ("ok", json.loads(json.dumps(result)))
        def send_error(self, i, code, msg): out["r"] = ("err", code, msg)
        def send_message(self, m): pass
        def async_handle_exception(self, msg, err): out["r"] = ("exc", repr(err))
    conn = Conn()

    async def call(type_, **kw):
        n[0] += 1
        msg = {"id": n[0], "type": type_, **kw}
        handler, schema = cmds[type_]
        out.pop("r", None)
        handler(hass, conn, msg if schema is False else schema(msg))
        for _ in range(300):
            if "r" in out: break
            await asyncio.sleep(0.05)
        return out.get("r")

    now = dt_util.now()
    flat = RateTable(peak=0.29, offpeak=0.13, offpeak_start=time(23, 30), offpeak_end=time(7, 30))

    # ---- no battery yet: the sized charge has no capacity to size
    save(sized_charge=True)
    assert coord.advice_view(now, flat)["sized"]["target_pct"] is None
    opts.clear(); coord.apply_settings({})

    r = await call("homepower/device/save", device={"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": port}})
    assert r[0] == "ok", r
    await coord.async_refresh()
    a = coord.adapters[0]
    caps = a.config.caps

    # ---- everything off: nothing shown, nothing acted on
    assert coord.advice_view(now, flat) == {} and coord._frost_floor(now) == 0 and not coord._storm_number_on()
    assert not any(x["key"].startswith("hint:") for x in coord.setup_check())
    sensor = UnmeteredLoad(coord, entry)
    assert not sensor.available and sensor.native_value is None and coord.unmetered_w() is None
    assert "advice" in json.loads(json.dumps(coord.view()))
    await coord._refresh_advice()                          # nothing switched on: no forecast asked for
    assert coord._advice_weather == {}
    print("off      : nothing shown or acted on")

    # ---- each cycle's records: losses, standard-rate import, nights, runs, frost
    t = coord.meter.totals
    coord._cheap_now = False
    coord.sockets = [{"socket_id": "s1", "name": "Fridge"}, {"socket_id": "s2", "name": "Old"}, {"socket_id": "s3", "feeds_battery": True},
                    {"socket_id": "s4", "name": "Desk", "parent": "a"}]     # on a battery's backup sockets: not the house's (#264)
    coord.socket_readings = {"s1": {"w": 60.0}, "s2": {"w": 30.0, "stale": True}, "s4": {"w": 90.0}}
    on = Actual(online=True, soc=60, power_w=-200)
    coord._watch_advice(now, 1000.0, {"a": on}, flat)                      # the first step: where the counters are
    t["bat:a_in"] = t.get("bat:a_in", 0.0) + 2.0
    t["grid_in"] = t.get("grid_in", 0.0) + 1.0
    coord._watch_advice(now, 1060.0, {"a": on}, flat)
    t["bat:a_out"] = t.get("bat:a_out", 0.0) - 5.0                          # a counter that went down: no step
    coord._watch_advice(now, 1120.0, {"a": Actual(online=True, soc=None)}, flat)
    coord._watch_advice(now, 1180.0, {}, flat)                              # not read this cycle
    coord._watch_advice(now, 1240.0, {"a": Actual(online=False)}, None)
    day = now.strftime("%Y-%m-%d")
    assert abs(coord.losses.days[day]["a"]["in"] - 2.0) < 0.01 and coord.peak_import.days[day]["kwh"] == 1.0, (coord.losses.days, coord.peak_import.days)
    assert coord.peak_import.days[day]["causes"]["a"] == {"fixed_output": 1}
    # one HomePower holds itself is not said to be on its own schedule (#1233)
    st, still = coord._snap.devices["a"], Actual(online=True, soc=60, power_w=0)
    was = st.desired, st.decision
    dry = coord.settings
    for i, (mode, decision, test_run) in enumerate(((Mode.HOLD, Decision.OK, False), (Mode.CHARGE, Decision.OK, False),
                                                    (Mode.HOLD, Decision.SKIP_PROTECTED, False), (Mode.HOLD, Decision.APPLY, True))):
        # (protected, or in a test run: it is sent nothing, #1237)
        st.desired, st.decision, coord.settings = Desired(mode), decision, replace(dry, dry_run=test_run)
        t["grid_in"] += 1.0
        coord._watch_advice(now, 1250.0 + i, {"a": replace(still, protected=decision is Decision.SKIP_PROTECTED)}, flat)
    (st.desired, st.decision), coord.settings = was, dry
    assert coord.peak_import.days[day]["causes"]["a"] == {"fixed_output": 1, "told": 2, "not_discharging": 2}, coord.peak_import.days
    # a battery not reading: the day's top and bottom level are not taken from the others' (#553)
    real_comb = coord._combined
    before = list(coord.nights.days[day]["soc"] or [])
    coord._combined = lambda acts: {"soc": 99.0, "online": 1, "total": 2}
    coord._watch_advice(now, 1300.0, {"a": on}, flat)
    assert (coord.nights.days[day]["soc"] or []) == before, (before, coord.nights.days[day])
    coord._combined = lambda acts: {"soc": 99.0, "online": 2, "total": 2}
    coord._watch_advice(now, 1360.0, {"a": on}, flat)
    assert coord.nights.days[day]["soc"][0] == 99.0, coord.nights.days[day]
    coord._combined = real_comb
    print("records  : losses, standard-rate import, nights")

    # ---- appliance runs: a per-cycle energy sensor, a power sensor, junk and a missing one
    save(appliance_extras=True, appliance_energy_entities="sensor.wash, sensor.printer, sensor.junk, sensor.gone, sensor.noun")
    hass.states.async_set("sensor.wash", "0.2", {"unit_of_measurement": "kWh", "friendly_name": "Washer"})
    hass.states.async_set("sensor.printer", "0.25", {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.junk", "x", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.noun", "300")
    for i, (w, p) in enumerate((("0.2", "0.25"), ("0.5", "0.25"), ("900", "0.25"))):
        hass.states.async_set("sensor.wash", w, {"unit_of_measurement": "kWh" if i < 2 else "Wh", "friendly_name": "Washer"})
        hass.states.async_set("sensor.printer", p, {"unit_of_measurement": "kW"})
        coord._watch_runs(now + timedelta(minutes=i), 2000.0 + 60 * i, 60.0, 0.2)
    v = coord.advice_view(now, flat)["runs"]
    assert v["sensor.wash"]["name"] == "Washer" and v["sensor.wash"]["now"]["kwh"] == 0.7, v
    assert v["sensor.printer"]["now"]["kwh"] > 0 and v["sensor.gone"]["name"] == "sensor.gone"
    print("runs     :", v["sensor.wash"]["now"], v["sensor.printer"]["now"])

    # ---- the frost heater: a power sensor, a switch, junk; the reserve on a cold night
    save(frost_entity="sensor.heater", temp_sensor_entity="sensor.out")
    hass.states.async_set("sensor.out", "-3", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.heater", "1.5", {"unit_of_measurement": "kW"})
    night = datetime.combine(now.date(), time(22, 0), now.tzinfo)
    coord._watch_frost(night, 60.0)
    hass.states.async_set("sensor.heater", "bad", {})
    coord._watch_frost(night, 60.0)
    hass.states.async_set("sensor.heater", "800", {})
    coord._watch_frost(night, 600.0)                                         # a long gap: nothing counted
    save(frost_entity="switch.heater", frost_load_w=2000, temp_sensor_entity="", weather_entity="weather.home")
    hass.states.async_set("switch.heater", "on")
    coord._watch_frost(night, 60.0)
    hass.states.async_set("switch.heater", "off")
    coord._watch_frost(night, 60.0)
    save(frost_entity="switch.missing")
    coord._watch_frost(night, 60.0)
    save(frost_entity="")
    coord._watch_frost(night, 60.0)
    rec = coord.frost.nights[now.date().isoformat()]
    assert abs(rec["kwh"] - (0.025 + 2000 * 60 / 3.6e6)) < 1e-6 and rec["low"] == -3, rec
    assert coord._frost_floor(night) == 0 and coord.frost_view == {}                  # frost setting off
    save(frost_below_c=0.0, frost_entity="switch.heater", frost_load_w=0)
    coord._advice_weather = {"night": now.date().isoformat(), "low": -4.0}
    assert coord._frost_floor(night) == 0 and coord.frost_view["reserve_kwh"] is None    # nothing learnt, no power typed
    save(frost_load_w=2000)
    pct = coord._frost_floor(night)
    assert coord.frost_view["guess"] and coord.frost_view["reserve_kwh"] == 12.0 and pct > caps.min_soc, coord.frost_view
    coord.frost.nights["2000-01-01"] = {"kwh": 3.0, "low": -5.0}
    pct2 = coord._frost_floor(night)
    assert not coord.frost_view["guess"] and coord.frost_view["reserve_kwh"] == 3.0 and pct2 < pct
    used, rec["kwh"] = rec["kwh"], 1.6                       # the heater has used over half of it: half is still kept (#1335)
    assert caps.min_soc < coord._frost_floor(night) <= (pct2 + caps.min_soc) / 2 + 1, coord.frost_view
    rec["kwh"] = 3.2
    assert coord._frost_floor(night) == 0 and not coord.frost_view["active"]
    rec["kwh"] = used
    real_kept, mgr.kept_back = mgr.kept_back, lambda did: caps.min_soc + 20      # above its own backup reserve, where it stops (#1153)
    assert coord._frost_floor(night) == pct2 + 20
    mgr.kept_back = real_kept
    a.config.extra["control_enabled"] = False             # monitor-only: the level is worked out over all of them, for show
    assert coord._frost_floor(night) == pct2
    a.config.extra["control_enabled"] = True
    early = datetime.combine(now.date() + timedelta(days=1), time(3, 0), now.tzinfo)
    assert coord._frost_floor(early) == pct2                                    # 03:00: still that night
    assert coord._frost_floor(datetime.combine(now.date(), time(10, 0), now.tzinfo)) == 0 and coord.frost_view["night"] is None
    coord._advice_weather = {"night": now.date().isoformat(), "low": 5.0}
    assert coord._frost_floor(night) == 0 and not coord.frost_view["active"]   # a mild night
    print("frost    : reserve", pct, "% (guessed),", pct2, "% (learnt)")

    # ---- backup mode from a number
    assert not coord._storm_number_on()
    # an entity that says "storm" and then drops out does not end backup mode; "off" does, and so do 12 hours (#798)
    ent = "binary_sensor.warning"
    save(storm_entity=ent)
    assert not coord.backup_active                                                # not there yet: nothing said
    def says(state):
        hass.states.async_set(ent, state) if state else hass.states.async_remove(ent)
        return coord.backup_active
    assert [says(x) for x in ("off", "unavailable", "on", "unavailable", "unknown", None, "off", "unavailable")] == [False, False, True, True, True, True, False, False]
    assert says("on") and says("unavailable") and coord.backup_by() == "storm"
    seen = coord._event_state["storm_seen"]
    coord._event_state["storm_seen"] = [ent, (dt_util.utcnow() - timedelta(hours=11)).isoformat()]
    assert coord.backup_active
    for gone in ([ent, (dt_util.utcnow() - timedelta(hours=13)).isoformat()], [ent, "junk"], [ent, "2026-01-01"], [ent], 5, ["binary_sensor.other", seen[1]]):
        coord._event_state["storm_seen"] = gone                                   # too long ago, a damaged save, another entity
        assert not coord.backup_active and "storm_seen" not in coord._event_state, gone
    save(storm_entity="")
    save(storm_number_entity="sensor.lightning")
    assert not coord._storm_number_on()                                         # no level set
    save(storm_below=20.0)
    assert not coord._storm_number_on()                                         # no such sensor
    hass.states.async_set("sensor.lightning", "35", {"unit_of_measurement": "km"})
    assert not coord.backup_active
    hass.states.async_set("sensor.lightning", "12", {"unit_of_measurement": "km"})
    assert coord.backup_active and coord.advice_view(now, flat)["storm"]["on"]
    hass.states.async_set("sensor.lightning", "unknown")
    assert coord._storm_value() is None and coord.backup_active               # held for an hour after the last strike nearby
    coord._storm_until = -1e18
    assert not coord.backup_active
    save(storm_number_entity="weather.home", storm_below=None, storm_above=60.0)
    hass.states.async_set("weather.home", "rainy", {"wind_gust_speed": 72, "temperature": 3, "temperature_unit": "°C"})
    assert coord._storm_value() == 72 and coord._storm_number_on()
    hass.states.async_set("weather.home", "rainy", {"temperature": 3, "temperature_unit": "°C"})
    assert coord._storm_value() is None
    coord._advice_weather = {"gust": 50.0, "gust_for": "weather.home"}
    hass.states.async_set("weather.home", "rainy", {"wind_gust_speed": "n/a", "wind_speed": 30, "temperature": 3, "temperature_unit": "°C"})
    assert coord._storm_value() == 50.0
    coord._advice_weather = {"gust": 90.0, "gust_for": "weather.other"}   # read from the entity chosen before (#278)
    assert coord._storm_value() == 30.0
    coord._storm_until = -1e18
    print("storm    : distance and gusts")

    # ---- away mode from zone.home (offered by the setup hints)
    save(away_entity="zone.home")
    hass.states.async_set("zone.home", "0")
    assert coord.away
    hass.states.async_set("zone.home", "2")
    assert not coord.away
    # ...and the rest level only once nobody has been home for a day (#608); HomePower's own Away switch at once
    import datetime as _dt
    t0 = _dt.datetime(2026, 12, 17, 13, tzinfo=_dt.timezone.utc)
    hass.states.async_set("zone.home", "0")
    assert not coord._away_long(t0) and coord._event_state["away_since"] == t0.isoformat()          # away from now
    assert not coord._away_long(t0 + _dt.timedelta(hours=5))                                         # an afternoon out
    assert coord._away_long(t0 + _dt.timedelta(hours=24))                                            # a day: rested
    hass.states.async_set("zone.home", "unavailable")                                                # a dropout: still away (#801)
    assert coord._away_long(t0 + _dt.timedelta(hours=24)) and coord._event_state["away_since"] == t0.isoformat()
    hass.states.async_set("zone.home", "0")
    coord._event_state["away_since"] = "not a time"
    assert not coord._away_long(t0) and coord._event_state["away_since"] == t0.isoformat()          # a damaged one: from now
    coord._event_state["away_since"] = "2026-12-16T13:00:00"
    assert not coord._away_long(t0) and coord._event_state["away_since"] == t0.isoformat()          # (no zone: from now)
    mgr.away = True
    assert coord._away_long(t0)                                                                      # the own switch: at once
    mgr.away = False
    hass.states.async_set("zone.home", "2")
    assert not coord._away_long(t0) and "away_since" not in coord._event_state                     # home again: forgotten

    # ---- the hourly forecast: gusts, tonight's low, the Energy dashboard's price
    calls = []

    async def forecasts(call: ServiceCall):
        calls.append(dict(call.data))
        ent = call.data["entity_id"]
        if ent == "weather.broken":
            raise ValueError("no forecast")
        if call.data["type"] == "hourly":
            return {ent: {"forecast": [{"datetime": (dt_util.now() + timedelta(hours=2)).isoformat(), "wind_gust_speed": 81}]}}
        tomorrow = dt_util.start_of_local_day(dt_util.now().date() + timedelta(days=(0 if dt_util.now().hour < 9 else 1)))
        return {ent: {"forecast": [{"datetime": tomorrow.isoformat(), "temperature": 2, "templow": 28.4}]}}
    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("weather.home", "rainy", {"temperature": 30, "temperature_unit": "°F"})
    prefs = {"energy_sources": ["junk", {"type": "solar"}, {"type": "grid", "flow_from": [{"stat_energy_from": "sensor.x"}, {"entity_energy_price": "sensor.price"}]}]}
    import homeassistant.components.energy.data as energy_data

    async def fake_manager(_hass):
        if prefs is None:
            raise RuntimeError("no energy")
        return SimpleNamespace(data=prefs)
    energy_data.async_get_manager = fake_manager
    save(setup_hints=True, frost_below_c=0.0, frost_entity="switch.heater", weather_entity="weather.home")
    await coord._refresh_advice()
    assert "energy_price" not in coord._advice_weather              # no Energy dashboard loaded: not read (#268)
    hass.states.async_set("weather.other", "rainy", {"temperature_unit": "°F"})
    save(weather_entity="weather.other")                            # another one picked: read at the next cycle, not in an hour (#1328)
    await coord._refresh_advice()
    assert coord._advice_weather["low_for"] == "weather.other", coord._advice_weather
    del calls[3:]
    save(weather_entity="weather.home")
    hass.config.components.add("energy")
    coord._advice_weather_at = -1e18
    await coord._refresh_advice()
    w = coord._advice_weather
    assert w["gust_for"] == "weather.home" and w["gust"] == 81 and w["low"] == -2.0 and w["energy_price"] == "sensor.price", w
    old = prefs                                                            # as Home Assistant 2027.1 stores them (#1218)
    prefs = {"sources": ["junk", {"resource": "gas", "type": "meter", "entity_energy_price": "sensor.gas"}, {"resource": "electricity", "type": "production"},
                         {"resource": "electricity", "type": "meter", "stat_energy_from": "sensor.x", "entity_energy_price": "sensor.price"}]}
    assert await coord._energy_price_entity() == "sensor.price"
    prefs = old
    await coord._refresh_advice()                                          # within the hour: not asked again
    assert len(calls) == 6, calls
    # the forecast fails for an hour: the gust and the night's low last given still count (#802), a gust for 12 hours at most
    async def nothing(call: ServiceCall):
        return {}
    hass.services.async_register("weather", "get_forecasts", nothing, supports_response=SupportsResponse.ONLY)
    coord._advice_weather_at = -1e18
    await coord._refresh_advice()
    w = coord._advice_weather
    assert w["gust"] == 81 and w["low"] == -2.0 and coord._storm_number_on()
    w["gust_at"] -= timedelta(hours=13)
    w["night"] = "2000-01-01"
    coord._advice_weather_at = -1e18
    await coord._refresh_advice()
    assert coord._advice_weather["gust"] is None and coord._advice_weather["low"] is None
    hass.services.async_register("weather", "get_forecasts", forecasts, supports_response=SupportsResponse.ONLY)
    coord._advice_weather_at = -1e18
    await coord._refresh_advice()
    assert coord._advice_weather["gust"] == 81
    coord._advice_weather_at = -1e18
    save(storm_number_entity="weather.broken", weather_entity="weather.broken")
    prefs = {"energy_sources": [{"type": "grid", "flow_from": []}]}
    await coord._refresh_advice()
    assert coord._advice_weather["gust"] is None and coord._advice_weather["low"] is None and coord._advice_weather["energy_price"] is None
    coord._advice_weather_at = -1e18
    prefs = None
    hass.states.async_remove("weather.broken")
    await coord._refresh_advice()
    assert coord._advice_weather["energy_price"] is None
    coord._advice_weather_at = -1e18
    real = coord._energy_price_entity

    async def boom():
        raise RuntimeError("bug")
    coord._energy_price_entity = boom
    await coord._refresh_advice()                                          # a bug in the advice never escapes
    coord._energy_price_entity = real
    assert not coord._advice_busy
    save(storm_number_entity="", storm_above=None, frost_below_c=None, frost_entity="", weather_entity="")
    print("forecast : gusts, night low, Energy price")

    # ---- setup hints: each offers one setting, changed only when accepted
    save(weekly_digest=True, away_entity="")
    hass.services.async_register("notify", "notify", lambda c: None)
    hass.states.async_set("person.me", "home")
    coord._advice_weather = {"energy_price": "sensor.price"}
    hass.states.async_set("sensor.price", "0.29")
    keys = {x["key"]: x for x in coord.setup_check() if x["key"].startswith("hint:")}
    hass.states.async_set("person.you", "home")
    assert {x["key"] for x in coord.setup_check() if x["key"].startswith("hint:")} == set(keys)     # worked out at most every 5 minutes (#271)
    save(price_offpeak=0.1)                                              # prices known (only a cheap rate typed): no price hint (#265)
    assert "hint:rates" not in {x["key"] for x in coord._setup_hints(now)}
    save(price_offpeak=None)
    assert set(keys) == {"hint:forecast", "hint:rates", "hint:away"}, keys          # no phone to offer: no notify hint
    assert keys["hint:forecast"]["action"] == "tab" and keys["hint:away"]["value"] == "zone.home" and keys["hint:rates"]["setting"] == "rates_entity"
    hass.services.async_register("notify", "pushover", lambda c: None)
    hass.states.async_set("sensor.forecast_energy_production_tomorrow", "12.3")
    coord._hints_cache = None
    h = {x["key"]: x for x in coord._setup_hints(now)}
    assert h["hint:notify"]["value"] == "notify.pushover" and h["hint:forecast"]["value"] == "sensor.forecast_energy_production_tomorrow"
    hass.services.async_register("notify", "mobile_app_phone", lambda c: None)
    coord._hints_cache = None
    assert {x["key"]: x for x in coord._setup_hints(now)}["hint:notify"]["value"] == "notify.mobile_app_phone"
    for extra in ({"cross_charge_watch": True}, {"full_charge_days": 30}, {"idle_drain_notify": True}):    # the newer messages count too
        save(weekly_digest=False, **extra)
        coord._hints_cache = None
        assert "hint:notify" in {x["key"] for x in coord._setup_hints(now)}, extra
        save(weekly_digest=True, **{k: type(v)() for k, v in extra.items()})
    save(notify_routes="urgent: notify.mobile_app_phone")                    # sent to a phone by who gets which messages (#432)
    coord._hints_cache = None
    assert "hint:notify" not in {x["key"] for x in coord._setup_hints(now)}
    save(notify_routes="")
    r = await call("homepower/settings/save", settings={"notify_service": "notify.mobile_app_phone"})        # "Use this"
    assert r[0] == "ok" and "hint:notify" not in {x["key"] for x in coord._setup_hints(now)}, r
    r = await call("homepower/settings/save", settings={"quiet_start": "22:00"})     # one end alone, the other not saved: refused
    assert r[0] == "err" and "both a start and an end" in str(r), r
    real_entries = hass.config_entries.async_entries          # (this harness's entry keeps no options: one that has them saved)
    hass.config_entries.async_entries = lambda d=None: [SimpleNamespace(data={}, options={"quiet_start": "22:00", "quiet_end": "07:00"})]
    r = await call("homepower/settings/save", settings={"quiet_end": "06:30"})          # read with the saved start
    assert r[0] == "ok", r
    r = await call("homepower/settings/save", settings={"quiet_end": "22:00"})
    assert r[0] == "err" and "different times" in str(r), r
    hass.config_entries.async_entries = real_entries
    save(quiet_start="", quiet_end="")
    await call("homepower/setup/dismiss", key="hint:away", dismissed=True)
    assert next(x for x in coord.setup_check() if x["key"] == "hint:away")["dismissed"]
    real_hints = coord._setup_hints
    coord._setup_hints = lambda now: 1 / 0
    assert not any(x["key"].startswith("hint:") for x in coord.setup_check())       # a bug in a suggestion never stops the check
    coord._setup_hints = real_hints
    save(setup_hints=False)
    print("hints    :", sorted(keys))

    # ---- messages: standard-rate import, a risen always-on load
    save(peak_import_notify=True, base_load_watch=True)
    coord.peak_import.days[day]["kwh"] = 0.8
    nights = HouseNights()
    t0 = datetime.combine(now.date() - timedelta(days=17), time(1, 0), now.tzinfo)
    for d in range(17):
        for i in range(70):
            nights.add(t0 + timedelta(days=d, minutes=2 * i), 50, 400 if d < 14 else 650, {"s1": 60.0})
    coord.nights = nights
    await coord._advice_messages(now)
    assert mgr.coordinator._event_state.get("peakimp_day") == day and coord._event_state.get("baseload_day") == day
    await coord._advice_messages(now)                                     # said once
    save(base_load_watch=False, peak_import_notify=False)
    await coord._advice_messages(now)
    assert "baseload_day" not in coord._event_state and "peakimp_day" not in coord._event_state    # (switched off: taken down, #448)
    print("messages : standard-rate import, always-on load risen")

    # ---- the Insights view with everything on
    save(losses_report=True, efficient_first=True, peak_import_watch=True, sized_charge=True, base_load_watch=True,
         frost_below_c=0.0, frost_entity="switch.heater", storm_number_entity="sensor.lightning", storm_below=20.0)
    coord._frost_floor(night)
    coord.losses.days["2000-01-01"] = {"a": {"in": 2.0, "out": 1.5, "s0": 5.0, "s1": 5.2, "cost": 0.2, "priced": 2.0, "idle": 0.1}}
    for d in range(1, 5):
        coord.nights.add(datetime.combine(now.date() - timedelta(days=d), time(6), now.tzinfo), 96, None, {})
        coord.nights.add(datetime.combine(now.date() - timedelta(days=d), time(18), now.tzinfo), 55, None, {})
    late = RateTable(peak=0.29, offpeak=0.13, offpeak_start=time(0, 0), offpeak_end=time(0, 30))       # its end already past today
    coord.profile.expected_wh = lambda start, hours, **_k: 9000.0
    v = coord.advice_view(datetime.combine(now.date(), time(12), now.tzinfo), late)
    assert set(v) >= {"losses", "efficient_first", "peak_import", "sized", "base_load", "frost", "storm"}, set(v)
    assert v["losses"]["a"]["loss_kwh_day"] == 0.3 and v["sized"]["target_pct"] is not None and v["sized"]["levels"]["top_pct"] == 96
    assert v["sized"]["held_kwh"] is not None and v["base_load"]["sockets"][0]["name"] == "Fridge" and all(x["name"] != "Desk" for x in v["base_load"]["sockets"]) and v["base_load"]["risen"]["now_w"] == 650
    # what the batteries lose on the way out counts once it is measured: 64 % there and back is 80 % one way (#877)
    full, real_overall = coord.readiness(), coord.health.overall
    assert v["sized"]["given_pct"] == 100, v["sized"]
    coord.health.overall = lambda *_a: 64.0
    w, less = coord.advice_view(datetime.combine(now.date(), time(12), now.tzinfo), late)["sized"], coord.readiness()
    assert w["given_pct"] == 80 and w["target_pct"] >= v["sized"]["target_pct"], (v["sized"], w)
    assert (full is None) == (less is None) and (full is None or (less["usable_kwh"] == full["usable_kwh"] and less["hours"] <= full["hours"])), (full, less)
    coord.health.overall = real_overall
    assert v["base_load"]["price"] is not None and v["base_load"]["unmetered_year"] is not None
    assert coord.advice_view(now, None)["sized"]["needs"] == "cheap_hours" and coord.advice_view(now, None)["base_load"]["price"] is None
    assert coord._avg_price(RateTable(offpeak_start=time(1), offpeak_end=time(2)), now) is None      # no prices at all
    coord.profile.expected_wh = lambda start, hours, **_k: None
    assert coord.advice_view(now, flat)["sized"]["target_pct"] is None
    assert sensor.available and sensor.native_value == coord.unmetered_w() and isinstance(coord.unmetered_w(), int)
    coord.nights = HouseNights()
    assert coord.unmetered_w() is None and coord.advice_view(now, flat)["base_load"] is None
    real_view = coord.losses.view
    coord.losses.view = lambda *a: 1 / 0
    assert coord.advice_view(now, flat) == {}                                 # a bug in the view never stops the live view
    coord.losses.view = real_view
    assert coord._wear_weights({"a": on}) == {"a": 1.0}                       # the most efficient first: one battery, no change
    print("view     : every card")

    # ---- an appliance's own delay start
    set_calls = []

    async def set_value(call: ServiceCall):
        set_calls.append(dict(call.data))
        if call.data["entity_id"] == "number.broken":
            raise ValueError("refused")
    hass.services.async_register("number", "set_value", set_value)
    hass.states.async_set("number.wash_delay", "0", {"unit_of_measurement": "h", "min": 0, "max": 24, "step": 1})
    hass.states.async_set("number.broken", "0", {"min": "x"})
    save(appliance_extras=False)
    r = await call("homepower/appliance/plan", entity_id="number.wash_delay", minutes=120, by="07:00", switch_off=True)
    assert r[0] == "err" and "delay-start" in r[2], r
    save(appliance_extras=True)
    run = (await call("homepower/appliance/plan", entity_id="number.wash_delay", minutes=120, by="07:00", switch_off=True))[1]
    assert run["state"] == "done" and "delay start set to" in run["note"] and set_calls[-1]["entity_id"] == "number.wash_delay", (run, set_calls)
    hass.states.async_set("number.gone_delay", "unavailable", {"unit_of_measurement": "h", "min": 0, "max": 24, "step": 1})
    told = await call("homepower/appliance/plan", entity_id="number.gone_delay", minutes=120, by="07:00", switch_off=True)
    assert told[0] == "err" and "unavailable" in told[2] and set_calls[-1]["entity_id"] == "number.wash_delay", told      # not said to be set (#828)
    # the cheapest start further off than the appliance can delay: set to its longest, and said (#266)
    cheap_at = (dt_util.now() + timedelta(hours=4)).replace(minute=0, second=0, microsecond=0)
    save(price_peak=0.3, price_offpeak=0.1, offpeak_start=f"{cheap_at:%H:%M}", offpeak_end=f"{cheap_at + timedelta(hours=3):%H:%M}")
    hass.states.async_set("number.short_delay", "0", {"unit_of_measurement": "h", "min": 0, "max": 1, "step": 1})
    run2 = (await call("homepower/appliance/plan", entity_id="number.short_delay", minutes=120, by=f"{cheap_at + timedelta(hours=3):%H:%M}", switch_off=True))[1]
    assert "its longest" in run2["note"] and set_calls[-1]["value"] == 1, (run2, set_calls)
    save(price_peak=None, price_offpeak=None, offpeak_start="", offpeak_end="")
    hass.states.async_set("number.long_min", "0", {"unit_of_measurement": "h", "min": 2, "max": 24, "step": 1})
    run3 = (await call("homepower/appliance/plan", entity_id="number.long_min", minutes=120, by="07:00", switch_off=True))[1]
    assert "its shortest" in run3["note"], run3                         # starts later than planned: said (#274)
    hass.states.async_set("number.inf_delay", "0", {"unit_of_measurement": "h", "min": "inf", "max": "nan", "step": "inf"})
    run4 = (await call("homepower/appliance/plan", entity_id="number.inf_delay", minutes=120, by="07:00", switch_off=True))[1]
    assert run4["state"] == "done" and 0 <= set_calls[-1]["value"] <= 24, (run4, set_calls)    # nan or inf: as if not given (#653)
    r = await call("homepower/appliance/plan", entity_id="number.broken", minutes=120, by="07:00", switch_off=True)
    assert r[0] == "err" and "could not set" in r[2], r
    print("delay    :", run["note"])

    # ---- kept over a restart, and forgotten with the battery
    await mgr.save_runtime()
    mgr2 = HomePowerManager(hass); await mgr2.async_load()
    assert set(mgr2.advice_data) == {"losses", "peak_import", "nights", "frost", "runs", "power_eff", "out_log", "recent", "cross", "full", "calibrate", "carbon", "voltage", "quiet", "bill", "gauge", "months", "heat", "heat_maybe", "heat_sent", "octopus", "curtail", "curtail_sent", "curtail_maybe", "prices"} and mgr2.advice_data["losses"]
    coord.set_config([], [], [])
    assert all("a" not in d for d in coord.losses.days.values())
    srv.close()
    coord.sockets = [{"socket_id": "s1", "name": "Fridge"}, {"socket_id": "s2", "name": "Old"}]
    coord.socket_readings = {"s1": {"w": 60.0}, "s2": {"w": 30.0, "stale": True}}
    # a plug that says nothing while its load is steady: its last reading stands at night too, while its energy would be counted (#1316)
    at2, house = (now - timedelta(days=9)).replace(hour=2), coord._house_now
    coord._house_now = lambda acts: 300.0
    socks = lambda: coord.nights.days[at2.strftime("%Y-%m-%d")]["sockets"]
    coord._watch_advice(at2, 1400.0, {"a": on}, flat)
    assert "s1" in socks() and "s2" not in socks(), socks()
    coord._socket_gaps.hold("s2", 30.0, 1400.0, day, 4, 0.2)
    coord._watch_advice(at2, 1410.0, {"a": on}, flat)
    assert socks()["s2"] == [30.0, 1], socks()
    coord._watch_advice(at2, 1400.0 + 12.1 * 3600, {"a": on}, flat)                 # silent for over 12 hours: no longer
    assert socks()["s2"] == [30.0, 1], socks()
    coord._socket_gaps.forget("s2")
    coord._house_now = house
    del coord.nights.days[at2.strftime("%Y-%m-%d")]
    print("E2E advice OK")


asyncio.run(main())
