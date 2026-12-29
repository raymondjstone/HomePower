"""New features through the real coordinator: goal planner, backup, peak shaving, alerts, accounting, persistence."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, sys, tempfile, datetime as dtm
import pytest
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant, ServiceCall, callback   # recording services run in the loop, in order
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
import custom_components.homepower.coordinator as C
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from hp.drivers.modbus import to_i32


async def make(tmp, port, options=None):
    hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1,
                        options=options or {}, pref_disable_new_entities=False, pref_disable_polling=False, source="user",
                        subentries_data=[], title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry)
    return hass, entry, mgr, coord


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp()
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    hass, entry, mgr, coord = await make(tmp, port)
    sent = []
    hass.services.async_register("persistent_notification", "create", callback(lambda call: sent.append(("create", call.data["notification_id"]))))
    hass.services.async_register("persistent_notification", "dismiss", callback(lambda call: sent.append(("dismiss", call.data["notification_id"]))))
    sp = lambda: to_i32(dev.hold[10071], dev.hold[10072], "big")
    await mgr.save_device({"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "grid_meter": "yes", "connection": {"host": "127.0.0.1", "port": port}, "control_enabled": True})
    now = dt_util.now()
    hhmm = lambda d: d.strftime("%H:%M")

    # --- goal planner: cheap window covers now, deadline in 3 h, battery at 62% -> charge now
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 7.5, "offpeak_start": hhmm(now - dtm.timedelta(hours=1)), "offpeak_end": hhmm(now + dtm.timedelta(hours=2))})
    await mgr.save_goal({"id": "Morning", "target_soc": 90, "by": hhmm(now + dtm.timedelta(hours=3))})
    await coord._async_update_data()
    v = coord.view()["devices"]["a"]
    print("goal     :", v["desired_mode"], v["desired_power_w"], v["reason"], "| setpoint", sp(), "| plan slots", len(coord.last_result.allocs))
    assert v["reason"].startswith("goal") and v["desired_mode"] == "charge" and sp() < 0
    # same goal but the cheap window is later: it must wait, not charge now
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": 7.5, "offpeak_start": hhmm(now + dtm.timedelta(hours=1)), "offpeak_end": hhmm(now + dtm.timedelta(hours=2, minutes=30))})
    coord._snap.devices["a"].last_applied = None
    await coord._async_update_data()
    v = coord.view()["devices"]["a"]
    print("goal wait:", v["desired_mode"], v["reason"], "| mode reg", dev.hold[10064])
    assert v["desired_mode"] != "charge" and dev.hold[10064] == 0
    await mgr.delete_goal("Morning")

    # --- backup mode: raise the reserve above the battery's 62% -> top up
    coord.apply_settings({"backup_reserve_pct": 80})
    await mgr.set_backup(True)
    coord._snap.devices["a"].last_applied = None
    await coord._async_update_data()
    v = coord.view()["devices"]["a"]
    print("backup   :", v["desired_mode"], v["reason"], "| setpoint", sp())
    assert v["reason"] == "backup reserve" and sp() < 0 and coord.view()["backup"] is True
    told = []                                    # its switch shows it at once, though a refresh soon after another waits (#1096)
    stop = coord.async_add_listener(lambda: told.append((mgr.backup, mgr.away)))
    real, coord.async_request_refresh = coord.async_request_refresh, lambda: asyncio.sleep(0)
    await mgr.set_away(True); await mgr.set_away(False); await mgr.set_backup(False)
    coord.async_request_refresh = real
    stop()
    assert told == [(True, True), (True, False), (False, False)], told

    # --- peak shaving using the grid reading the battery itself reports (300 W import)
    await coord._async_update_data()        # (the backup charge is let go first: it is not a peak to shave, #822)
    coord.apply_settings({"import_limit_w": 250, "peak_shaving": True})
    coord._snap.devices["a"].last_applied = None
    await coord._async_update_data()
    v = coord.view()["devices"]["a"]
    print("peak     :", v["desired_mode"], v["desired_power_w"], v["reason"], "| setpoint", sp())
    assert v["reason"] == "peak shaving" and sp() > 0
    coord.apply_settings({"import_limit_w": 7000, "peak_shaving": False})
    coord._snap.devices["a"].last_applied = None
    await coord._async_update_data()
    assert dev.hold[10064] == 0 and not mgr.forced, "handed back after the peak"

    # --- accounting: a forced charge at a known price creates cost; energy counters move
    await mgr.save_schedule({"id": "N", "start": hhmm(now - dtm.timedelta(minutes=5)), "end": hhmm(now + dtm.timedelta(hours=1)), "mode": "charge", "power_w": 2000})
    coord.apply_settings({"price_peak": 30.0, "price_offpeak": None})
    cost_before = coord.ledger.stored_cost("a")      # the energy already in it was costed at the 7.5p cheap rate set earlier
    lost0 = dict((coord.losses.days.get(dt_util.now().strftime("%Y-%m-%d")) or {}).get("a") or {})
    for _ in range(3):
        coord.meter._last = {k: (t - 120, w) for k, (t, w) in coord.meter._last.items()}
        await coord._async_update_data()
    day = dt_util.now().strftime("%Y-%m-%d")
    print("ledger   :", coord.ledger.days.get(day), "| bat in kWh", round(coord.meter.get("bat:a_in"), 4))
    # charging is bought (and remembered as the cost of the stored energy) but is not counted as a loss today
    assert coord.ledger.days[day]["bought"] > 0 and coord.meter.get("bat:a_in") > 0 and coord.ledger.saved(day) == 0
    # topping up at 30p raises the cost of the stored energy, but stays a blend (and under the cap of price / 0.75)
    assert cost_before is not None and cost_before < coord.ledger.stored_cost("a") <= 0.40 + 1e-9, (cost_before, coord.ledger.stored_cost("a"))
    # the battery losses are priced at what was paid for the energy put in, not at the (higher) cost per stored kWh
    lost = coord.losses.days[day]["a"]
    paid = (lost["cost"] - (lost0.get("cost") or 0)) / (lost["priced"] - (lost0.get("priced") or 0))
    assert abs(paid - 0.30) < 1e-6, (paid, lost0, lost)
    await mgr.delete_schedule("N")

    # --- persistence: energy + ledger + flags survive a restart
    await mgr.set_away(True)
    await coord.async_close()
    hass2, entry2, mgr2, coord2 = await make(tmp, port)
    print("restart  :", round(mgr2.energy.get("bat:a_in", 0), 4), "kWh in,", bool(mgr2.ledger_days), "ledger, away =", mgr2.away, "devices", list(mgr2.devices))
    assert mgr2.ledger_stores and "a" in mgr2.ledger_stores
    assert mgr2.energy["bat:a_in"] > 0 and mgr2.ledger_days and mgr2.away and "a" in mgr2.devices and mgr2.goals == {}
    assert round(coord2.meter.get("bat:a_in"), 4) == round(coord.meter.get("bat:a_in"), 4)

    # --- alerts: the battery disappears -> raised (no debounce here) with a notification
    C.OFFLINE_ALERT_AFTER_S = 0
    sys.modules["custom_components.homepower.coord_alerts"].OFFLINE_ALERT_AFTER_S = 0   # where the alert check reads it
    coord2.adapters, coord2.schedules, coord2.goals = mgr2.build()
    coord2.set_config(coord2.adapters, [], [])
    hass2.services.async_register("persistent_notification", "create", callback(lambda call: sent.append(("create", call.data["notification_id"]))))
    srv.close(); await srv.wait_closed()
    coord2._began -= 3600              # reads have failed for longer than "offline after" (a short failure only shows stale readings)
    for st in coord2._snap.devices.values():
        st.ok_mono = st.ok_mono and st.ok_mono - 3600
    await coord2._async_update_data()
    await asyncio.sleep(0.2)   # service calls are scheduled, not instant
    print("alerts   :", coord2.view()["alerts"], "| notifications", sent[-1:])
    # a lasting problem goes to Settings > Repairs (a notification only when Repairs is not available)
    from homeassistant.helpers import issue_registry as ir
    try:
        filed = any(d == "homepower" and i.startswith("offline_a_") for d, i in ir.async_get(hass2).issues)
    except Exception:  # noqa: BLE001 - issue registry not loaded in this bare instance
        filed = False
    assert "offline:a" in coord2.view()["alerts"] and (filed or ("create", "homepower_alert_offline:a") in sent), (filed, sent)
    print("repairs  :", "filed under Repairs" if filed else "notification (Repairs not loaded here)")
    await coord2.async_close()
    print("E2E4 OK")

asyncio.run(main())
