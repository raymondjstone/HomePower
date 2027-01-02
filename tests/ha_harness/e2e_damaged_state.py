"""HomePower must start whatever is in its saved state: old versions' files, and damaged values in the newer fields."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, copy, json, tempfile
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.core.serde import device_from_dict

GOOD_DEVICE = {"device_id": "e", "name": "Eco", "kind": "ecoflow_ultra_x", "control_enabled": False,
               "connection": {"sn": "BK61", "access_key": "a", "secret_key": "b", "region": "eu"}}

CASES = {
    "an old file with none of the newer fields": {"devices": [GOOD_DEVICE]},
    "newer fields with the wrong types": {"devices": [GOOD_DEVICE], "weather": {"temps": "x", "model": 5}, "traces": {"e": "junk", "f": [1, "x", {"mode": "charge"}]},
                                          "plan_log": {"2026-01-01": "junk", "2026-01-02": {"e": {"ps": [1]}}}, "charge_rates": {"e": "fast", "f": None},
                                          "ecoflow_orig": {"e": 5}, "confirmed": ["e", 7], "safe": "yes"},
    "newer fields empty": {"devices": [GOOD_DEVICE], "weather": {}, "traces": {}, "plan_log": {}, "charge_rates": {}, "ecoflow_orig": {}, "confirmed": [], "safe": False},
    "numbers that are not numbers": {"devices": [GOOD_DEVICE], "weather": {"temps": {"2026-01-01": [float("nan"), 5]}, "model": {"k": float("inf"), "days": "x", "r": None}},
                                     "charge_rates": {"e": float("nan")}},
}


async def start(saved, options=None):
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options=options or {},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass)

    async def load():
        return copy.deepcopy(saved)
    mgr._store.async_load = load
    await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    mgr.public_devices(); json.dumps(coord.view(), default=str); coord.diagnostics(); coord.debug_bundle(); coord.setup_check()
    return mgr, coord


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    for name, saved in CASES.items():
        try:
            mgr, coord = await start(saved)
        except Exception as err:  # noqa: BLE001
            print("FAIL", name, "->", repr(err))
            raise
        print("ok  ", name, "| safe =", mgr.safe, "| rates =", coord.rate_learner.rates)

    # #1127: a STREAM saved with the charging power once filled in for it, which it cannot reach, gets the right one; one typed is kept
    eco = {**GOOD_DEVICE, "kind": "ecoflow_stream_ultra_x", "capacity_wh": 3800, "max_discharge_w": 0, "min_soc": 10}
    mgr, coord = await start({"devices": [{**eco, "max_charge_w": 2300}, {**eco, "device_id": "f", "max_charge_w": 1000},
                                          {**eco, "device_id": "g", "kind": "ecoflow_stream_pro", "max_charge_w": 1500}, {**eco, "device_id": "h", "kind": ["?"]}]})
    assert [mgr.devices[x]["max_charge_w"] for x in "efg"] == [1200, 1000, 1050], mgr.devices
    assert device_from_dict(mgr.devices["e"]).caps.max_charge_w == 1200

    # random damage: junk in any of the saved fields, and in the settings (#647, #648, #649): it starts and runs a cycle every time
    import random
    from custom_components.homepower.core.settings import DEFAULTS
    rnd = random.Random(1)
    fields = ["advice", "appliances", "availability", "away", "backup", "budget", "capacity", "charge_rates", "confirmed", "daily", "divert_on", "ecoflow_orig",
              "energy", "event_state", "firmware", "forced", "forecast_days", "grid_events", "health", "hw_report", "hw_tokens", "ihd", "ledger",
              "ledger_stores", "overrides", "own_check", "paused", "plan_log", "profile", "pv_health", "pv_seen", "register_notes", "safe", "scenes",
              "setup_dismissed", "shadow", "socket_gaps", "socket_log", "solar_forecast", "suppressed", "tests", "traces", "trend", "trials", "usage",
              "warranty_seeded", "weather", "schedules", "goals", "meters", "sockets"]
    keys = ["2026-12-19", "2026-12", "e", "days", "pv", "load", "import", "export", "soc", "rates", "in", "out", "cost", "kwh", "totals", "w", "t",
            "at", "since", "temps", "model", "k", "r", "mode", "until", "start", "end", "did", "name", "id", "device_ids", "0", "glow", "auth"]
    junk = [None, 0, -1, 1.5, float("nan"), float("inf"), "", "x", "12", "2026-12-19", "2026-12-19T10:00:00+00:00", True, 10**30, [], {}]

    def j(d=0):
        r = rnd.random()
        if d < 4 and r < .4:
            return {rnd.choice(keys): j(d + 1) for _ in range(rnd.randint(0, 5))}
        if d < 4 and r < .55:
            return [j(d + 1) for _ in range(rnd.randint(0, 48 if d == 2 else 4))]
        return rnd.choice(junk)
    import custom_components.homepower.manager as M
    M.async_get_clientsession = lambda hass: None       # (no network in the test Home Assistant: the battery's reads just fail)
    good = {**GOOD_DEVICE, "kind": "ecoflow_stream_ultra_x", "capacity_wh": 5000, "max_charge_w": 2000, "max_discharge_w": 800, "min_soc": 10}
    mgr, coord = await start({"devices": [good], "tests": {"e": True, "f": {"ok": True}}})       # a test result that is not one (#651)
    assert mgr.tests == {"f": {"ok": True}}, mgr.tests
    for asked, kept in ((-1, set()), (1.5, set()), ("e", set()), (None, set()), ({"e": 1}, set()), (["e", 5, None], {"e"})):      # (#1398)
        mgr, coord = await start({"devices": [good], "hw_report": {"asked": asked, "never": False}})
        assert mgr.hw_asked == kept, (asked, mgr.hw_asked)
    for conn in (None, True, "x", [1]):                         # one battery's connection: the other goes on
        mgr, coord = await start({"devices": [{**good, "device_id": "f", "connection": conn}, good]})
        assert [a.config.device_id for a in coord.adapters] == ["e"] and [d["device_id"] for d in mgr.public_devices()] == ["f", "e"], conn
        assert list(mgr.unusable) == ["f"], mgr.unusable
    # a goal or schedule whose list of batteries or weekdays is not one (#1229): left out, never taken as "all batteries"; the rest stay
    row = {"name": "n", "start": "01:00", "end": "05:00", "mode": "charge", "by": "07:00", "target_soc": 90, "enabled": True}
    rows = [{**row, "id": "ok", "device_ids": ["e"], "days": [1, 0]}, {**row, "id": "none"}, {**row, "id": "bad", "device_ids": 5},
            {**row, "id": "null", "device_ids": None}, {**row, "id": "empty text", "device_ids": ""}, {**row, "id": "null inside", "device_ids": [None]},
            {**row, "id": "text days", "days": "12"}, {**row, "id": "null days", "days": None}, {**row, "id": "days inside", "days": [None]},
            {**row, "id": "days", "device_ids": [], "days": 1.5}]
    mgr, coord = await start({"devices": [good], "goals": rows, "schedules": rows})
    assert list(mgr.goals) == list(mgr.schedules) == ["ok", "none"], (mgr.goals, mgr.schedules)
    assert mgr.goals["ok"]["days"] == [0, 1] and mgr.goals["none"]["device_ids"] == [] and mgr.goals["none"]["days"] == [0, 1, 2, 3, 4, 5, 6]
    await coord._async_update_data()
    assert coord.view()
    await mgr.delete_device("e")                                # the only battery of "ok" goes: switched off, not turned to all batteries
    assert not mgr.schedules["ok"]["enabled"], mgr.schedules
    for _ in range(120):
        saved = {"devices": [good], **{k: j(1) for k in rnd.sample(fields, rnd.randint(1, 12))}}
        options = {k: rnd.choice(junk + ["25:00", "false"]) for k in rnd.sample(list(DEFAULTS), rnd.randint(0, 4))}
        mgr, coord = await start(saved, options)
        assert mgr.devices and coord.adapters, saved
        await coord._async_update_data()
    print("ok   120 randomly damaged saved states and settings: each starts and runs a cycle")
    print("E2E9 OK")


asyncio.run(main())
