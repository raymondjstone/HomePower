"""The safety nets: each part of HomePower that only adds something (an alert check, a summary line, a figure for the panel,
the Glow feed, a switch for surplus solar) is made to fail on purpose, and the rest carries on: the alerts still run, the
summary still goes out, the live view is still sent. Also the less common paths of the newer features."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.dirname(__file__)]

import asyncio, datetime as dtm, time
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401
import _home


def boom(*_a, **_k):
    raise RuntimeError("boom")


async def aboom(*_a, **_k):
    raise RuntimeError("boom")


async def main():
    h = await _home.Home().start(batteries=("a",))
    hass, mgr, coord = h.hass, h.mgr, h.coord
    did = "a"
    notes = []

    async def note(key, msg, raised):
        notes.append((key, raised))
    real_notify, coord._notify = coord._notify, note

    # ---- alerts: each newer check that fails leaves the others running
    t = time.monotonic()
    for name in ("_end_snoozes", "_check_grid_sources", "_check_meters_reversed"):
        real = getattr(coord, name)
        setattr(coord, name, aboom)
        coord.alerts.observe(f"offline:{did}", False, t, 0)
        await coord._check_alerts(t, list(coord.adapters))          # (raises nothing: the failure is logged)
        setattr(coord, name, real)
    print("alerts   : a failing snooze end, grid comparison or meter-direction check does not stop the alerts")

    # a grid-reading alert that cannot be sent does not stop the others
    coord._notify = aboom
    coord.alerts.observe("griddisagree:bat.a|glow", True, t - 1000, 0)
    coord._snap.devices[did].actual = None
    await coord._check_grid_sources(t)                               # it clears (no readings): the take-down fails, logged
    coord._notify = note
    print("alerts   : a grid alert that cannot be sent is logged, the check carries on")

    # the daily summary still goes out when its extra lines cannot be worked out
    real_extras, coord._summary_extras = coord._summary_extras, boom
    text = coord._daily_summary(dtm.datetime(2026, 11, 30, 8, tzinfo=dtm.timezone.utc), {"soc": 50, "stored_kwh": 5, "runtime_h": None})
    assert text.startswith("Home battery 50%"), text
    coord._summary_extras = real_extras
    print("summary  : sent without its extra lines when they fail")

    # ---- labels: a solar string's alert names the string; a silenced alert whose label cannot be worked out keeps its saved one
    assert coord.alert_label(f"pv:{did}:3").endswith("solar string - PV3"), coord.alert_label(f"pv:{did}:3")
    mgr.suppressed["alarm:a:x"] = {"label": "saved label", "at": "", "until": ""}
    real_label, coord.alert_label = coord.alert_label, boom
    assert [x["label"] for x in coord._suppressed_view()] == ["saved label"]
    coord.alert_label = real_label
    mgr.suppressed.clear()
    print("labels   : PV string named; a label that cannot be made keeps the saved one")

    # ---- the live view is always sent: the house figure and the big-load search may fail
    real_house, coord._house_load = coord._house_load, boom
    assert coord._house_now({}) is None
    coord._house_load = real_house
    from custom_components.homepower.core import loads
    real_big, loads.big_load_sensors = loads.big_load_sensors, boom
    coord._big_cache = None
    assert coord._big_loads() == []
    loads.big_load_sensors = real_big
    coord._big_cache = None
    hass.states.async_set("sensor.wallbox_power", "7000", {"device_class": "power", "unit_of_measurement": "W", "friendly_name": "Wallbox"})
    big = {i["key"]: i for i in coord.setup_check()}.get("big_loads")
    assert big and not big["ok"] and "wallbox" in big["detail"].lower(), big
    print("view     : the house figure and the big-load search may fail; an EV charger no rule covers is pointed out")

    # ---- diagnostics never show a key
    a0 = coord.adapters[0]
    a0.config.extra["connection"] = {**a0.config.extra.get("connection", {}), "secret_key": "SECRET", "access_key": "ACCESS"}
    conn = coord.diagnostics()[did]["connection"]
    assert conn["secret_key"] == "***" and conn["access_key"] == "***", conn
    for k in ("secret_key", "access_key"):
        a0.config.extra["connection"].pop(k)
    print("diag     : keys masked")

    # ---- what-if: says plainly what it needs
    coord.apply_settings({**coord.config_entry.options, "compare_tariffs": "Go; peak=0.30; cheap=0.10; window=00:30-05:30; export=0.05"})
    try:
        coord.whatif(7, {"reserve": 10}, {"reserve": 20})
        raise AssertionError("no history accepted")
    except ValueError as err:
        assert "at least 3 days" in str(err) or "tariff" in str(err), err
    print("what-if  : asks for the history it needs")

    # ---- forecast extras: the learnt base load that cannot be worked out, and a day with no daylight
    real_learnt, coord._learnt_base_load = coord._learnt_base_load, boom
    coord._solar_ceilings(dtm.datetime.now(dtm.timezone.utc), {}, None)
    assert coord.solar_room["base_load_learnt_w"] is None
    coord._learnt_base_load = real_learnt
    noon = dtm.datetime(2026, 12, 1, 12, tzinfo=dtm.timezone.utc)
    assert coord._learnt_base_load(noon, noon) is None
    print("forecast : the learnt base load may fail or have no daylight to go on")

    # ---- the Glow feed: a broker that refuses, and an unsubscribe that fails, are both contained
    from homeassistant.components import mqtt as _mqtt
    from custom_components.homepower.glow_local import GlowLocal
    real_sub = _mqtt.async_subscribe
    _mqtt.async_subscribe = aboom
    hass.config.components.add("mqtt")
    g = GlowLocal()
    await g.async_start(hass)
    assert g._unsub is None
    _mqtt.async_subscribe = real_sub
    hass.config.components.remove("mqtt")
    g._unsub = boom
    g.stop()
    assert g._unsub is None
    print("glow     : a refused subscribe or a failing unsubscribe is contained")

    # ---- a switch for surplus solar that cannot be switched does not stop anything
    await coord._switch("switch.immersion", True)                # (no such service here: the call fails)
    print("divert   : a switch that cannot be switched is logged")

    # ---- meters: removing one whose entities cannot be removed; an announced meter at an address HomePower already reads
    await mgr.save_meter({"meter_id": "m", "name": "Meter", "kind": "anker_smart_meter_gen2", "connection": {"host": "10.9.9.9"}}, new=True)
    from homeassistant.helpers import entity_registry as er
    real_get = er.async_get
    er.async_get = boom
    await mgr.delete_meter("m")
    er.async_get = real_get
    assert "m" not in mgr.meters
    await mgr.save_meter({"meter_id": "m", "name": "Meter", "kind": "anker_smart_meter_gen2", "connection": {"host": "10.9.9.9"}}, new=True)
    mgr.found_meters.clear()
    await mgr.meter_announced("10.9.9.9", 502, "AZVDNSL0000000001", "A17X8")
    assert not mgr.found_meters, "the meter it reads is not offered again"
    print("meters   : entities that cannot be removed; an announced meter HomePower reads already")

    # a meter's energy sensor once the meter is removed: no value, unavailable (never an error)
    from custom_components.homepower import sensor as S
    sens = S.MeterEnergy(coord, h.entry, mgr.meters["m"], "grid_in")
    await mgr.delete_meter("m")
    assert sens.native_value is None and sens.available is False
    print("meters   : a removed meter's energy sensor has no value")

    # a battery that reports solar is remembered as having panels
    mgr.pv_seen.discard(did)
    h.fakes[did].put(10002, 800)
    await coord.async_refresh(); await coord.async_refresh()
    assert did in mgr.pv_seen
    print("panels   : a battery reporting solar is remembered as having panels")

    # the online weather forecast's fetch (cold-weather boost): a reply is read, an error page is no forecast
    from aiohttp import web
    app = web.Application()
    async def ok(r):
        return web.json_response({"daily": {"temperature_2m_min": [-3.0]}})

    async def gone(r):
        return web.Response(status=404, text="no")
    app.router.add_get("/ok", ok)           # (handlers are coroutines: aiohttp deprecates plain functions)
    app.router.add_get("/gone", gone)
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    port = site._server.sockets[0].getsockname()[1]
    import aiohttp
    from homeassistant.helpers import aiohttp_client
    session = aiohttp.ClientSession()            # (Home Assistant's shared one needs its network set-up, not made here)
    real_session, aiohttp_client.async_get_clientsession = aiohttp_client.async_get_clientsession, lambda _h: session
    try:
        assert await coord._fetch_json(f"http://127.0.0.1:{port}/ok") == {"daily": {"temperature_2m_min": [-3.0]}}
        assert await coord._fetch_json(f"http://127.0.0.1:{port}/gone") is None
    finally:
        aiohttp_client.async_get_clientsession = real_session
        await session.close()
        await runner.cleanup()
    print("weather  : the online forecast is read, an error page is no forecast")

    # a battery HomePower reaches only through Home Assistant entities (no driver of its own): details, but no settings
    from custom_components.homepower.core.serde import ValidationError
    real_ad = mgr._adapters[did]
    mgr._adapters[did] = (real_ad[0], SimpleNamespace())
    det = await mgr.device_details(did)
    assert det["registers"] is None and det["raw"] is None and "actual" in det, det
    try:
        await mgr.set_device_setting(did, "charge_limit", 80)
        raise AssertionError("a setting was accepted")
    except ValidationError as err:
        assert "no settings" in str(err)
    mgr._adapters[did] = real_ad
    print("details  : a battery reached through Home Assistant entities: details shown, no settings")

    # a restore that fails part way puts everything back, and says why
    before = dict(mgr.devices)
    real_apply = mgr._apply
    async def refuse():
        raise ValidationError("refused at the end")
    mgr._apply = refuse
    try:
        await mgr.import_all(mgr.export_all({}), None)
        raise AssertionError("the failed restore was accepted")
    except ValidationError as err:
        assert "refused at the end" in str(err)
    mgr._apply = real_apply
    assert mgr.devices == before
    print("restore  : a restore that fails part way changes nothing")

    # a battery that does not answer a command in time: the command gives up with a reason (control of the others goes on);
    # Test control gives up the same way rather than hanging
    from custom_components.homepower import coordinator as C
    from custom_components.homepower.core.models import Desired, Mode
    a0, st0 = coord.adapters[0], coord._snap.devices[did]
    real_apply_fn, real_limit = a0.apply, C.APPLY_TIMEOUT_S
    async def hang(_want):
        await asyncio.sleep(5)
    a0.apply, C.APPLY_TIMEOUT_S = hang, 0.05
    try:
        await coord._apply_and_verify(a0, st0, Desired(Mode.CHARGE, 1000), [])
        assert st0.last_error and "did not answer the command within 0.05 s" in st0.last_error, st0.last_error
        res = await coord.test_control(did)
        assert res["ok"] is False and "did not answer" in str(res), res
    finally:
        a0.apply, C.APPLY_TIMEOUT_S = real_apply_fn, real_limit
    print("timeouts : a command or Test control the battery does not answer in time gives up with a reason")

    # a forecast or energy sensor whose state is not a number is no reading
    hass.states.async_set("sensor.fc_odd", "lots", {"unit_of_measurement": "kWh"})
    coord.apply_settings({**coord.config_entry.options, "forecast_entity": "sensor.fc_odd"})
    assert coord._kwh("sensor.fc_odd") is None and coord._forecast_kwh() is None
    hass.states.async_set("sensor.fc_odd", "4500", {"unit_of_measurement": "Wh"})
    assert coord._kwh("sensor.fc_odd") == 4.5 and coord._forecast_kwh() == 4.5          # (in Wh: turned into kWh)
    coord.apply_settings({**coord.config_entry.options, "forecast_entity": ""})
    print("forecast : a state that is not a number is no reading; Wh is turned into kWh")

    # cold weather: a learnt link between cold and use, and a colder day forecast, raise the overnight target
    today = dtm.date.today()
    for n in range(1, 5):
        coord.temp_log.days[(today - dtm.timedelta(days=n)).isoformat()] = [12.0 * 400, 400]   # mild days lately (400 readings)
    coord.cold_model.fit = lambda *a, **k: None
    coord.cold_model.k = 400.0
    async def cold(_day):
        return -4.0, "test forecast"
    coord._tomorrow_temp = cold
    coord.apply_settings({**coord.config_entry.options, "weather_boost": True})
    coord._weather_at = -1e9                  # (not 0: a CI machine may have been up for under an hour)
    await coord._refresh_weather()
    assert coord.weather["status"] == "raising the overnight target" and coord.weather["extra_wh"] > 0, coord.weather
    coord.apply_settings({**coord.config_entry.options, "weather_boost": False})
    print("weather  : a colder day forecast raises the overnight target")

    # a grid sensor that is picked but has no reading: the next source in the order is used
    hass.states.async_set("sensor.my_grid", "unavailable", {"unit_of_measurement": "W"})
    coord.apply_settings({**coord.config_entry.options, "grid_import_entity": "sensor.my_grid", "grid_order": "sensor,battery,meter,glow,cloud"})
    assert coord.settings.grid_entity == "sensor.my_grid"           # (the option is grid_import_entity)
    await coord.async_refresh()
    assert coord.grid_source_key != "sensor" and coord.grid_source != "sensor.my_grid", coord.grid_source
    hass.states.async_set("sensor.my_grid", "640", {"unit_of_measurement": "W"})
    await coord.async_refresh()
    assert coord.grid_source == "sensor.my_grid" and coord.last_grid == 640, (coord.grid_source, coord.last_grid)
    coord.apply_settings({**coord.config_entry.options, "grid_import_entity": ""})
    print("grid     : a picked sensor with no reading hands over to the next source")

    # removing a battery whose "readings missed" alert is up takes the alert down with it
    coord.alerts.observe(f"countgap:{did}", True, time.monotonic() - 10, 0)
    notes.clear()
    await mgr.delete_device(did)
    await hass.async_block_till_done()
    assert (f"countgap:{did}", False) in notes and f"countgap:{did}" not in coord.alerts.keys(), notes
    print("removed  : a removed battery's readings-missed alert goes with it")

    coord._notify = real_notify
    await h.stop()
    print("E2E SAFETY NETS OK")


asyncio.run(main())
