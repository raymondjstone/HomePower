"""Room for solar through the real coordinator: forecast found, sunrise/sunset from the home location, ceilings shown,
grid charging capped, and the setup check asking for a forecast when there is none."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, tempfile, datetime as dtm
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.core.rates import RateTable
from custom_components.homepower.coordinator import HomePowerCoordinator


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Dublin"))
    # Home Assistant's clock is fixed at 03:00 on a June night: the room left for solar depends on how much of the day's sun
    # is still to come, so a real clock made this pass in the morning and fail in the late afternoon.
    fixed = dtm.datetime(2026, 6, 15, 3, 0, tzinfo=dt_util.get_time_zone("Europe/Dublin"))
    dt_util.now = lambda time_zone=None: fixed.astimezone(time_zone) if time_zone else fixed
    dt_util.utcnow = lambda: fixed.astimezone(dtm.timezone.utc)
    tmp = tempfile.mkdtemp()
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    hass.config.latitude, hass.config.longitude, hass.config.elevation = 53.35, -6.26, 10     # Dublin
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_update_entry=lambda e, **kw: None)
    hass.services.async_register("persistent_notification", "create", lambda call: None)
    hass.services.async_register("persistent_notification", "dismiss", lambda call: None)

    await mgr.save_device({"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "grid_meter": "yes", "solar": "yes",
                           "connection": {"host": "127.0.0.1", "port": port}, "control_enabled": True})
    now = dt_util.now()
    hhmm = lambda d: d.strftime("%H:%M")
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 14.0, "base_load_w": 300,
                          "offpeak_start": hhmm(now - dtm.timedelta(hours=1)), "offpeak_end": hhmm(now + dtm.timedelta(hours=1))})
    await coord._async_update_data()

    # --- no forecast: solar counts as zero, nothing capped, and the setup check asks for one
    chk = {i["key"]: i for i in coord.setup_check()}
    print("no fcast :", chk["solar_forecast"]["ok"], "|", coord.view()["solar_room"].get("missing"))
    assert not chk["solar_forecast"]["ok"] and "Forecast.Solar" in chk["solar_forecast"]["detail"]
    assert coord.view()["solar_room"]["missing"] == "forecast" and not coord.view()["solar_room"]["batteries"]

    # --- a big forecast (the user's 'tomorrow' sensor, plus what it said yesterday for today): batteries get a ceiling
    hass.states.async_set("sensor.fc_tomorrow", "40", {"unit_of_measurement": "kWh"})
    mgr.forecast_days[now.date().isoformat()] = 40.0
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 14.0, "base_load_w": 300, "forecast_entity": "sensor.fc_tomorrow",
                          "offpeak_start": hhmm(now - dtm.timedelta(hours=1)), "offpeak_end": hhmm(now + dtm.timedelta(hours=1))})
    await coord._async_update_data()
    room = coord.view()["solar_room"]
    # --- "use 75% of the forecast": planning and the Overview use 30 of the 40 kWh, the comparison keeps 40
    full = sum(b["solar_kwh"] for b in room["batteries"].values())
    # --- the coming day's forecast: today's until sunset, tomorrow's after (also with no sensor picked)
    morning, evening = dt_util.now().replace(hour=2), dt_util.now().replace(hour=23)
    kept, found = coord._forecast_as_given, {morning.date().isoformat(): 12.0, (morning.date() + dtm.timedelta(days=1)).isoformat(): 20.0}
    coord._forecast_as_given = lambda _now: dict(found)           # as Forecast.Solar / Solcast found by themselves would
    assert not coord.settings.forecast_entity or coord._forecast_kwh() == 40.0
    assert coord._goal_forecast(morning) == 12.0 and coord._goal_forecast(evening) == 20.0
    coord._forecast_as_given = kept
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 14.0, "base_load_w": 300, "forecast_entity": "sensor.fc_tomorrow",
                          "offpeak_start": hhmm(now - dtm.timedelta(hours=1)), "offpeak_end": hhmm(now + dtm.timedelta(hours=1)),
                          "forecast_use_pct": 75})
    assert coord._goal_forecast(evening) == 30.0
    await coord._async_update_data()
    view = coord.view()
    assert abs(sum(b["solar_kwh"] for b in view["solar_room"]["batteries"].values()) - full * 0.75) < 0.02
    assert view["solar_forecast"]["tomorrow_kwh"] == 30.0 and view["solar_forecast"]["use_pct"] == 75
    assert coord._forecast_as_given(dt_util.now())[(now.date() + dtm.timedelta(days=1)).isoformat()] == 40.0
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 14.0, "base_load_w": 300, "forecast_entity": "sensor.fc_tomorrow",
                          "offpeak_start": hhmm(now - dtm.timedelta(hours=1)), "offpeak_end": hhmm(now + dtm.timedelta(hours=1))})
    await coord._async_update_data()
    room = coord.view()["solar_room"]
    print("room     :", {k: room.get(k) for k in ("day", "sunrise", "sunset", "charge_ends", "forecast_kwh")}, room["batteries"])
    assert {i["key"]: i for i in coord.setup_check()}["solar_forecast"]["ok"]
    assert room["forecast_kwh"] == 40.0 and room["sunrise"] < room["sunset"]
    ceiling = room["batteries"]["a"]["ceiling"]
    assert ceiling < 100 and room["batteries"]["a"]["solar_kwh"] == 40.0                  # the only solar battery gets it all
    tomorrow = (now.date() + dtm.timedelta(days=1)).isoformat()
    assert mgr.forecast_days[tomorrow] == 40.0, "tomorrow's forecast is remembered for after midnight"

    # --- grid charging is capped at the ceiling and says why
    await mgr.save_schedule({"id": "night", "start": hhmm(now - dtm.timedelta(minutes=5)), "end": hhmm(now + dtm.timedelta(minutes=50)),
                             "mode": "charge", "power_w": 2000})
    coord._snap.devices["a"].last_applied = None
    await coord._async_update_data()
    st = coord._snap.devices["a"]
    print("schedule :", st.desired, "|", st.reason)
    assert "room left for solar" in st.reason and (st.desired.target_soc == ceiling or st.desired.mode.value == "hold")

    # --- solar from another inverter: a battery that measures the house soaks it up too, and gets room; a plug-in one does not
    devs = [FakeAnker(), FakeAnker()]
    srvs = [await asyncio.start_server(d.handle, "127.0.0.1", 0) for d in devs]
    await mgr.save_device({"device_id": "house", "name": "House", "kind": "anker_e5000_pro", "grid_meter": "yes", "solar": "no",
                           "connection": {"host": "127.0.0.1", "port": srvs[0].sockets[0].getsockname()[1]}, "control_enabled": True})
    await mgr.save_device({"device_id": "plug", "name": "Plug", "kind": "anker_e5000_pro", "grid_meter": "no", "solar": "no",
                           "connection": {"host": "127.0.0.1", "port": srvs[1].sockets[0].getsockname()[1]}, "control_enabled": True})
    await coord._async_update_data()
    room = coord.view()["solar_room"]
    assert set(room["batteries"]) == {"a"}, room["batteries"]                     # no other solar measured yet: panels only
    mgr.pv_seen.add("~other_solar")                                              # solar from another inverter has been measured
    await coord._async_update_data()
    room = coord.view()["solar_room"]
    print("other    :", room["other_solar_batteries"], {k: v["solar_kwh"] for k, v in room["batteries"].items()})
    assert set(room["batteries"]) == {"a", "house"} and room["other_solar_batteries"] == ["House"], room
    assert abs(sum(b["solar_kwh"] for b in room["batteries"].values()) - 40.0) < 0.02     # the forecast shared, not doubled
    # a plug-in battery whose paired meter saw that solar by day: counted at night too (when the ceilings are worked out)
    devs[1].put(10004, 800)                                     # 3rd party PV through its paired meter, by day
    await coord._async_update_data()
    assert "~ext:plug" in mgr.pv_seen
    devs[1].put(10004, 0)                                       # night
    await coord._async_update_data()
    room = coord.view()["solar_room"]
    assert set(room["batteries"]) == {"a", "house", "plug"}, room["batteries"]
    await mgr.delete_device("plug")
    assert "~ext:plug" not in mgr.pv_seen
    mgr.pv_seen.discard("~other_solar")
    await mgr.delete_device("house")
    for x in srvs:
        x.close()

    # --- the learnt base load: shown beside the typed one; used only when chosen, and only once it is known
    room = coord.view()["solar_room"]
    assert room["base_load_learnt_w"] is None and room["base_load_used"] == "typed" and room["base_load_w"] == 300, room
    coord.profile.avg = {"wd": [700.0] * 48, "we": [700.0] * 48}; coord.profile.n = {"wd": [5] * 48, "we": [5] * 48}
    await coord._async_update_data()
    room = coord.view()["solar_room"]
    assert room["base_load_learnt_w"] == 700 and room["base_load_used"] == "typed" and room["base_load_w"] == 300, room
    typed_ceiling = room["batteries"]["a"]["ceiling"]
    opts = {"price_peak": 30.0, "price_offpeak": 14.0, "base_load_w": 300, "base_load_auto": True, "forecast_entity": "sensor.fc_tomorrow",
            "offpeak_start": hhmm(now - dtm.timedelta(hours=1)), "offpeak_end": hhmm(now + dtm.timedelta(hours=1))}
    coord.apply_settings(opts)
    await coord._async_update_data()
    room = coord.view()["solar_room"]
    assert room["base_load_used"] == "learnt" and room["base_load_w"] == 700 and room["batteries"]["a"]["ceiling"] >= typed_ceiling, room
    print("base load: learnt", room["base_load_learnt_w"], "W; ceiling", typed_ceiling, "->", room["batteries"]["a"]["ceiling"])
    coord.apply_settings({**opts, "solar_room": False})               # room for solar off: the learnt figure is still shown
    await coord._async_update_data()
    assert coord.view()["solar_room"]["base_load_learnt_w"] == 700, coord.view()["solar_room"]
    coord.apply_settings({**opts, "base_load_auto": False})
    await coord._async_update_data()

    # --- the hardware-report prompt: a battery that passed Test control days ago and follows the plan is asked about once
    assert coord.view()["hw_report_ask"] == []
    mgr.tests["a"] = {"ok": True, "at": (dt_util.now() - dtm.timedelta(days=4)).isoformat(), "steps": []}
    real_view = coord.plan_log.view
    coord.plan_log.view = lambda did, now, hours=24: {"rows": [], "match_pct": 92}
    assert coord.view()["hw_report_ask"] == ["anker_e5000_pro"], coord.view()["hw_report_ask"]
    await mgr.hw_report_answered(["anker_e5000_pro", "x" * 5000, 7, "no_such_kind"], False)     # (only battery types are kept)
    assert coord.view()["hw_report_ask"] == [] and mgr.hw_asked == {"anker_e5000_pro"}, mgr.hw_asked
    again = HomePowerManager(hass); await again.async_load()
    assert again.hw_asked == {"anker_e5000_pro"} and again.hw_never is False, "the answer is kept over a restart"
    await mgr.hw_report_answered([], True)
    again = HomePowerManager(hass); await again.async_load()
    assert again.hw_never is True
    coord.plan_log.view = real_view
    print("hw ask   : asked once per type after Test control and a few days of control; never is kept")

    # --- late evening with no cheap-rate window: charging "ends" now, after today's sunset, so the room is left for tomorrow's sun
    late = dt_util.now().replace(hour=23, minute=30)
    coord._solar_ceilings(late, {a.config.device_id: coord._snap.devices[a.config.device_id].actual for a in coord.adapters}, None)
    tomorrow = (late.date() + dtm.timedelta(days=1)).isoformat()
    assert coord.solar_room["day"] == tomorrow and coord.solar_room["charge_ends"] == "23:30", coord.solar_room
    print("evening  : after sunset with no cheap window the room is for tomorrow's sun")
    # --- outside the cheap window: charging ends when the coming window does, not now (#337); a running dispatch charges now
    night = RateTable(peak=0.3, offpeak=0.13, offpeak_start=dtm.time(23, 30), offpeak_end=dtm.time(7, 30))
    evening = dt_util.now().replace(hour=18, minute=3, second=0, microsecond=0)
    acts = {a.config.device_id: coord._snap.devices[a.config.device_id].actual for a in coord.adapters}
    coord._solar_ceilings(evening, acts, night)
    assert coord.solar_room["charge_ends"] == "07:30" and coord.solar_room["day"] == tomorrow, coord.solar_room
    real_dispatching = coord._dispatching
    coord._dispatching = lambda: True
    coord._solar_ceilings(evening, acts, night)
    coord._dispatching = real_dispatching
    assert coord.solar_room["charge_ends"] == "18:03", coord.solar_room
    print("between  : outside the cheap window charging ends with the coming one")
    # --- a battery overdue a full charge (#360), with the room let off it: no room kept, so it gets to 100 %
    capped = coord._solar_ceilings(evening, acts, night)
    assert "a" in capped, (capped, coord.solar_room)
    coord.apply_settings({**opts, "base_load_auto": False, "full_charge_days": 2, "full_charge_lift": True})
    coord.full_charge.first["a"] = (evening.date() - dtm.timedelta(days=5)).isoformat()
    coord.full_charge.last.pop("a", None)
    assert "a" not in coord._solar_ceilings(evening, acts, night) and coord.solar_room["batteries"]["a"]["full_due"], coord.solar_room
    coord.apply_settings({**opts, "base_load_auto": False})
    print("full due : no room kept for solar on a battery overdue a full charge")

    # --- switched off: nothing capped
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 14.0, "solar_room": False, "forecast_entity": "sensor.fc_tomorrow",
                          "offpeak_start": hhmm(now - dtm.timedelta(hours=1)), "offpeak_end": hhmm(now + dtm.timedelta(hours=1))})
    await coord._async_update_data()
    assert "room left" not in coord._snap.devices["a"].reason and coord.view()["solar_room"]["enabled"] is False
    await coord.async_close()
    srv.close(); await srv.wait_closed()
    print("E2E8 OK")

asyncio.run(main())
