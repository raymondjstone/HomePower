"""End-to-end: real HomeAssistant core object + real coordinator/manager + simulated Anker battery."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, sys, tempfile, pathlib
from unittest.mock import patch
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.core.models import Mode
from hp.drivers.modbus import to_i32


async def main():
    tmp = tempfile.mkdtemp()
    hass = HomeAssistant(tmp)
    hass.config.config_dir = tmp
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    from homeassistant.helpers import storage
    dev = FakeAnker()
    srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1,
                        options={"import_limit_w": 7000}, pref_disable_new_entities=False, pref_disable_polling=False,
                        source="user", subentries_data=[], title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass)
    await mgr.async_load()
    adapters, schedules, goals = mgr.build()
    coord = HomePowerCoordinator(hass, entry, mgr, adapters, schedules, goals)
    mgr.coordinator = coord

    # add the battery through the real manager (autofills capacity & limits from the simulated device)
    d = await mgr.save_device({"device_id": "garage", "name": "Garage", "kind": "anker_e5000_pro",
                               "connection": {"host": "127.0.0.1", "port": port}})
    print("saved    :", {k: d[k] for k in ("capacity_wh", "max_charge_w", "max_discharge_w", "min_soc", "control_enabled")})
    assert d["capacity_wh"] == 10000 and d["control_enabled"] is False

    # monitor-only: a schedule exists but nothing may be written
    now = dt_util.now()
    start, end = (now - __import__("datetime").timedelta(minutes=5)).strftime("%H:%M"), (now + __import__("datetime").timedelta(hours=1)).strftime("%H:%M")
    await mgr.save_schedule({"id": "Night", "start": start, "end": end, "mode": "charge", "power_w": 2000, "target_soc": 100})
    await coord._async_update_data()
    v = coord.view()["devices"]["garage"]
    print("monitor  :", v["desired_mode"], v["reason"], "| decision", v["decision"], "| writes", dev.writes)
    assert dev.writes == [] and v["desired_mode"] == "charge" and v["power_w"] == 1500
    assert coord.why[-1]["mode"] == "charge" and coord.why[-1]["unsent"] == "monitor_only", coord.why[-1]      # planned, not told (#1246)
    for on, word in ((lambda: setattr(mgr, "paused", True), "paused"), (lambda: coord.apply_settings({"dry_run": True}), "test_run")):
        await mgr.save_device({**mgr.devices["garage"], "control_enabled": True})
        on()
        await coord._async_update_data()
        assert coord.why[-1]["unsent"] == word and dev.writes == [], coord.why[-1]
        mgr.paused = False

    coord.apply_settings({"dry_run": False})
    # allow control: the schedule is applied and verified
    await mgr.save_device({**mgr.devices["garage"], "control_enabled": True})
    await coord._async_update_data()
    sp = to_i32(dev.hold[10071], dev.hold[10072], "big")
    print("control  :", "mode reg", dev.hold[10064], "setpoint", sp, "| forced", sorted(mgr.forced))
    assert dev.hold[10064] == 3 and sp == -2000 and "garage" in mgr.forced

    # cold (4 °C) and offering 300 W: charged gently, unless its own option says it heats itself when asked (#689). One that
    # refuses the full power is charged gently again at once, and the option stays off for an hour
    dev.inp[10156] = 40
    dev.inp[10036], dev.inp[10037] = 0, 300
    async def setpoint():
        coord._snap.devices["garage"].last_apply = None
        await coord._async_update_data()
        return to_i32(dev.hold[10071], dev.hold[10072], "big")
    await mgr.save_device({**mgr.devices["garage"]})                 # (read afresh: its temperature is read every few minutes)
    assert await setpoint() == -300, coord.view()["devices"]["garage"]["reason"]
    await mgr.save_device({**mgr.devices["garage"], "self_heats": True})
    assert mgr.devices["garage"]["self_heats"] is True and await setpoint() == -2000
    assert "heats itself" in coord._snap.devices["garage"].reason and coord.last_result.heating == {"garage"}
    coord._snap.devices["garage"].unconfirmed = 2             # (as when its setpoint does not take)
    coord._watch_heating("garage", coord._snap.devices["garage"], True, __import__("time").monotonic())
    assert await setpoint() == -300 and not coord.last_result.heating
    await mgr.save_device({**mgr.devices["garage"], "self_heats": False})
    dev.inp[10156], dev.inp[10036], dev.inp[10037] = 250, 0, 3600
    print("cold     : asked gently; with its option on, for full power until it refuses")

    # schedule removed -> the engine hands the battery back
    await mgr.delete_schedule("Night")
    coord._snap.devices["garage"].last_apply = None
    await coord._async_update_data()
    print("handback :", "mode reg", dev.hold[10064], "setpoint", to_i32(dev.hold[10071], dev.hold[10072], "big"), "| forced", sorted(mgr.forced))
    assert dev.hold[10064] == 0 and not mgr.forced

    # manual override, then pause
    coord.set_override(["garage"], __import__("hp.core.models", fromlist=["Desired"]).Desired(Mode.DISCHARGE, 900), 30)
    await coord._async_update_data()
    assert to_i32(dev.hold[10071], dev.hold[10072], "big") == 900
    await mgr.set_paused(True)
    coord.clear_override()
    coord._snap.devices["garage"].last_apply = None
    before = len(dev.writes)
    await coord._async_update_data()
    assert len(dev.writes) == before, "paused: nothing may be written"
    await mgr.set_paused(False)
    print("override/pause OK")

    # diagnostics, preview, test_control, energy, savings views
    diag = coord.diagnostics()["garage"]
    print("diag     :", diag["driver"], diag["online"], diag["word_order"], diag["connection"])
    from custom_components.homepower.core.models import Desired as _De, Mode as _Mo
    coord.set_override(["garage"], _De(_Mo.CHARGE, 900), 200)       # running: it is what happens next, whatever the schedules say (#949)
    first = coord.preview_view(24)["segments"]["garage"][0]
    assert (first["mode"], first["power_w"], first["source"]) == ("charge", 900, "manual override"), first
    assert first["end"] == coord.overrides["garage"][1].isoformat(), first
    coord.clear_override(["garage"])
    pv = coord.preview_view(24)
    print("preview  :", list(pv), len(pv["conflicts"]))
    res = await coord.test_control("garage")
    print("test     :", res["ok"], [(s["name"], s["ok"]) for s in res["steps"]])
    assert res["ok"], res
    # the grid down (the battery running the house) or its own protection: the test sends nothing
    from custom_components.homepower.core.models import Actual as _Act
    ad = next(x for x in coord.adapters if x.config.device_id == "garage")
    real_read, real_apply, sent = ad.read, ad.apply, []
    async def off_grid_read():
        return _Act(online=True, soc=50, power_w=0, off_grid=True, protected=True)
    async def no_apply(*a, **k):
        sent.append(a)
    ad.read, ad.apply = off_grid_read, no_apply
    try:
        res = await coord.test_control("garage")
    finally:
        ad.read, ad.apply = real_read, real_apply
    assert not res["ok"] and not sent and "grid is down" in res["steps"][-1]["detail"], (res, sent)
    print("test     : refused while the grid is down; nothing sent")
    # at its own charge limit it would take no charge: tried with a discharge (#1047)
    async def at_its_limit():
        return _Act(online=True, soc=80, power_w=0, limits=(80, 10, None, False))
    ad.read, ad.apply = at_its_limit, no_apply
    real_sleep = asyncio.sleep
    asyncio.sleep = lambda s, *a: real_sleep(0)
    try:
        await coord.test_control("garage")
    finally:
        ad.read, ad.apply, asyncio.sleep = real_read, real_apply, real_sleep
    assert sent[0][0].mode is Mode.DISCHARGE, sent
    print("view keys:", sorted(coord.view())[:8], "...")
    # safe mode pauses before it hands back, so a cycle running in between cannot force a battery again
    order, real = [], coord.release_all
    async def watch(force=False, closing=False):
        order.append((mgr.paused, mgr.safe)); await real(force=force, closing=closing)
    coord.release_all = watch
    await mgr.set_safe(True)
    assert order == [(True, True)] and mgr.paused and mgr.safe, order
    assert coord.view()["safe"] and coord.view()["paused"]        # (an open page follows it, #1088)
    coord.release_all = real
    await mgr.set_safe(False)
    assert not mgr.paused and not mgr.safe
    assert not coord.view()["safe"]
    print("safe     : paused before handing back")
    # a manual override is kept over a restart (saved with the runtime state, read back by a new manager)
    from custom_components.homepower.core.models import Desired
    coord.set_override(["garage"], Desired(Mode.HOLD), 30)
    await mgr.save_runtime()
    m2 = HomePowerManager(hass); await m2.async_load()
    back = HomePowerCoordinator._load_overrides(m2.overrides_data)
    assert back == coord.overrides and back["garage"][0].mode is Mode.HOLD, (back, coord.overrides)
    coord.clear_override()
    print("override : kept over a restart")
    # switched to monitor-only after failing: the "not following" / "command failed" state clears (nothing is being sent)
    st = coord._snap.devices["garage"]; ad = next(x for x in coord.adapters if x.config.device_id == "garage")
    was = ad.config.extra.get("control_enabled", True)
    st.unconfirmed, st.last_error = 9, "refused"; ad.config.extra["control_enabled"] = False
    await coord.async_refresh()
    assert st.unconfirmed == 0 and st.last_error is None and st.decision is None, (st.unconfirmed, st.last_error, st.decision)
    ad.config.extra["control_enabled"] = was
    print("monitor  : old failures cleared once nothing is sent")
    await coord.async_close()
    srv.close(); await srv.wait_closed()
    print("E2E OK")

asyncio.run(main())
