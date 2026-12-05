"""More optional ideas (#285-#294) against real Home Assistant: each off by default and changing nothing, then switched on:
bad-data periods left out of a battery's figures, and the rest added as they are built."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile
from datetime import datetime, time, timedelta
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
from custom_components.homepower.core.models import Actual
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


    r = await call("homepower/device/save", device={"device_id": "b1", "name": "A", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": port}})
    assert r[0] == "ok", r
    await coord.async_refresh()

    # ---- bad data (#285): off, nothing left out; a period by name, then the battery renamed: it follows the name
    assert coord.view()["bad_data"] is None and not coord.bad_data
    coord.health.weeks = {"2026-W47": {"b1": {"in": 10.0, "out": 6.0}}, "2026-W49": {"b1": {"in": 10.0, "out": 9.0}}}
    assert len(coord.health.efficiency("b1")) == 2
    r = await call("homepower/settings/save", settings={"bad_data": "nonsense"})
    assert r[0] == "err" and "line 1" in r[2], r
    save(bad_data="A: 2026-11-16 to 2026-11-22 # faulty\nghost: 2026-11-16 to 2026-11-22")
    v = coord.view()
    assert v["bad_data"]["unmatched"] == ["ghost"] and v["bad_data"]["periods"]["b1"][0]["note"] == "faulty", v["bad_data"]
    assert v["health"]["b1"]["left_out_weeks"] == 1 and coord.health.efficiency("b1") == [("2026-W49", 90.0)]
    assert coord.capacity.bad is coord.bad_data and coord.losses.bad is coord.bad_data
    a = coord.adapters[0]
    a.config.name = "Renamed"
    coord.set_config(coord.adapters, coord.schedules, coord.goals)
    assert not coord.bad_data and len(coord.health.efficiency("b1")) == 2
    save(bad_data="")
    assert coord.view()["bad_data"] is None
    print("bad data : ok")

    # ---- efficiency by power level (#287): recorded always, shown and used only when switched on
    assert "power_eff" not in coord.advice_view(now, None)
    for i in range(30):
        coord.power_eff.add("2026-12-01", "b1", 60.0 * i, 5.0 - 0.1 * i, -500, 0.0, 0.09)
        coord.power_eff.add("2026-12-01", "x2", 60.0 * i, 5.0 - 0.1 * i, -500, 0.0, 0.06)
    save(power_eff_report=True)
    v = coord.advice_view(now, None)
    assert v["power_eff"]["b1"]["discharge"][0] == 90.0 and v["power_eff_first"] is False, v
    real = coord.adapters
    two = [real[0], SimpleNamespace(config=SimpleNamespace(device_id="x2", name="X2", caps=real[0].config.caps, extra={}))]
    coord.adapters = two
    coord._house_now = lambda actuals: 800
    base = coord._wear_weights({})
    save(power_eff_first=True)
    w = coord._wear_weights({})
    assert w["b1"] == 1.0 and w["x2"] < 0.3 and w != base, (w, base)
    coord._house_now = lambda actuals: None             # house unknown: the usual sharing
    assert coord._wear_weights({}) == base
    coord._house_now = lambda actuals: 5000              # nothing measured at that power: the usual sharing
    assert coord._wear_weights({}) == base
    save(efficient_first=True)
    assert coord._wear_weights({}) == {"b1": 1.0, "x2": 1.0}      # (no round trips measured: no change)
    coord.adapters = real
    del coord._house_now
    save(power_eff_report=False, power_eff_first=False, efficient_first=False)
    await mgr.save_runtime()
    mgr2 = HomePowerManager(hass); await mgr2.async_load()
    assert mgr2.advice_data["power_eff"]["2026-12-01"]["b1"]
    print("power eff: ok")

    # ---- the usual use follows the temperature (#288): off, the learned use as it is; on, moved by the day's difference
    start = dt_util.now()
    coord.profile.expected_wh = lambda t, h: 8000.0
    coord.weather = {"day_delta_wh": 2400.0}
    assert coord._usage_wh(start, 12) == 8000.0
    save(temp_load=True)
    assert coord._usage_wh(start, 12) == 9200.0
    coord.weather = {}
    assert coord._usage_wh(start, 12) == 8000.0
    save(temp_load=False)
    del coord.profile.expected_wh
    print("temp load: ok")

    srv.close()
    print("E2E more ideas OK")


asyncio.run(main())
