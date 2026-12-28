"""The last corners nothing else reaches: the panel set up on a Home Assistant that has its web parts, Repairs and
notifications failing, a disabled forecast sensor, older Home Assistant device lookups, closing EcoFlow live feeds,
probing a battery with no driver, limits estimated for batteries without a power setpoint, clean-ups before the control
loop exists and an X1 meter read that does not finish in time."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
from types import SimpleNamespace

import custom_components.homepower as hp
from custom_components.homepower import entity as E
from custom_components.homepower import meter_sources as MS
from custom_components.homepower import websocket_api as W


def boom(*a, **kw):
    raise OSError("boom")


async def nothing(*a, **kw):
    return None


async def panel_ok():
    """With Home Assistant's web parts there, the panel API and the sidebar panel are set up and nothing is reported."""
    h = await _home.Home().start()
    hass = h.hass
    from homeassistant.components import frontend, panel_custom

    notes, static, extra = [], [], []
    real = (hp._notify, W.async_register, getattr(hass, "http", None), frontend.async_remove_panel,
            panel_custom.async_register_panel, frontend.add_extra_js_url)
    hp._notify = lambda hass, key, message: notes.append(key)
    W.async_register = lambda hass: None

    async def register_static(paths):
        static.extend(paths)
    hass.http = SimpleNamespace(async_register_static_paths=register_static)
    frontend.async_remove_panel = lambda *a, **kw: None
    asked = []

    async def newer(hass, handle_safe_area=False, **kw):
        asked.append(handle_safe_area)

    async def older(hass, webcomponent_name, frontend_url_path, module_url, sidebar_title, sidebar_icon, require_admin, config):
        asked.append("older")
    panel_custom.async_register_panel = nothing
    frontend.add_extra_js_url = lambda hass, url: extra.append(url)
    try:
        data = {}
        await hp._async_setup_ui_api(hass, data)
        # the cards' file is offered with the static files, before the first battery read, not later with the panel (#691)
        early = list(extra)
        await hp._async_register_panel(hass)
        # the page keeps clear of a phone's status bar itself: said to a Home Assistant that asks, and only to one (#1078)
        for register in (newer, older):
            panel_custom.async_register_panel = register
            await hp._async_register_panel(hass)
        assert asked == [True, "older"], asked
    finally:
        (hp._notify, W.async_register, hass.http, frontend.async_remove_panel,
         panel_custom.async_register_panel, frontend.add_extra_js_url) = real
    assert data == {"ui_api": True} and static and not notes, (data, static, notes)
    assert early == extra and len(extra) == 1 and "homepower-card.js" in extra[0], (early, extra)
    # set up again after a reload (the panel left in place): neither taken down nor registered again, so whoever has it open
    # stays in it rather than being sent to the default dashboard
    PANEL_URL = hp.PANEL_URL
    hass.data.setdefault(frontend.DATA_PANELS, {})[PANEL_URL] = object()
    took = []
    frontend.async_remove_panel, frontend.add_extra_js_url = (lambda *a, **kw: took.append("removed")), (lambda hass, url: took.append(url))
    try:
        await hp._async_register_panel(hass)
    finally:
        frontend.async_remove_panel, frontend.add_extra_js_url = real[3], real[5]
    assert took == [], took
    from homeassistant.helpers import issue_registry as ir
    assert h.coord._repair("offline:a", "A is offline", True) and [d for d, _ in ir.async_get(hass).issues] == [hp.DOMAIN]
    ir.async_create_issue(hass, "other", "x", is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key="x")
    from homeassistant.components import persistent_notification as pn
    for nid in ("homepower_alert_offline:a", "homepower_phone_failed", "homepower_export", "someone_elses"):
        pn.async_create(hass, "text", notification_id=nid)
    hp._remove_panel(hass)                                     # (turned off: it goes; HA's own removal, nothing left behind)
    assert PANEL_URL not in hass.data[frontend.DATA_PANELS]
    assert [d for d, _ in ir.async_get(hass).issues] == ["other"]               # its Repairs with it (#804), no one else's
    assert set(pn._async_get_or_create_notifications(hass)) == {"homepower_export", "someone_elses"}          # its alerts too (#1066)
    was, pn._async_get_or_create_notifications = pn._async_get_or_create_notifications, None
    hp._remove_panel(hass)                                     # (a Home Assistant that keeps them another way: nothing breaks)
    pn._async_get_or_create_notifications = was
    print("panel    : set up when Home Assistant's web parts are there")
    await h.stop()


async def coordinator_corners():
    h = await _home.Home().start()
    hass, coord, mgr = h.hass, h.coord, h.mgr
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers import issue_registry as ir

    # Repairs not available at start: the old ones are left, the start carries on
    real_ir, ir.async_get = ir.async_get, boom
    coord._clear_stale_repairs()
    ir.async_get = real_ir

    # the grid sensor set positive when exporting: "in use" is read reversed when judging the grid readings
    coord.apply_settings({**coord.config_entry.options, "grid_invert": True})
    assert "inuse" in coord._grid_flipped()
    coord.apply_settings({**coord.config_entry.options, "grid_invert": False})
    assert "inuse" not in coord._grid_flipped()

    # a disabled Forecast.Solar sensor (and one that is not a sensor) is not used
    def ent(eid, uid, disabled=None):
        return SimpleNamespace(entity_id=eid, domain=eid.split(".")[0], platform="forecast_solar", unique_id=uid, disabled_by=disabled)
    rows = [ent("sensor.forecast_solar_p1_energy_production_today", "p1_energy_production_today", disabled="user"),
            ent("number.forecast_solar_p1_energy_production_tomorrow", "p1_energy_production_tomorrow"),
            ent("sensor.forecast_solar_p2_energy_production_today", "p2_energy_production_today")]
    real_er, er.async_get = er.async_get, lambda hass: SimpleNamespace(entities={r.entity_id: r for r in rows})
    coord._fc_at = float("-inf")
    try:
        got = coord._forecast_entities()
    finally:
        er.async_get = real_er
    assert got["today"] == ["sensor.forecast_solar_p2_energy_production_today"] and got["tomorrow"] == [], got

    # the hardware report made before the version is known
    real_version = hp.VERSION
    del hp.VERSION
    try:
        assert coord.hardware_report()["homepower"] is None
    finally:
        hp.VERSION = real_version

    # an X1's limits that cannot be taken off, and the notification saying so failing too: the deletion still goes on
    from homeassistant.components import persistent_notification as pn
    a = coord.adapters[0]
    did = a.config.device_id
    a.driver.set_grid_limits = nothing
    coord._event_state[f"x1lim:{did}:export"] = 500

    async def unreachable(*a, **kw):
        raise OSError("no answer")
    real_lim, coord._x1_limits = coord._x1_limits, unreachable
    real_pn, pn.async_create = pn.async_create, boom
    try:
        await coord.release_x1_limits(did)
    finally:
        coord._x1_limits, pn.async_create = real_lim, real_pn
    assert not any(k.startswith(f"x1lim:{did}:") for k in coord._event_state)
    print("coord    : Repairs and notifications failing, grid reversed, a disabled forecast, no version")

    # the manager: closing an EcoFlow live feed with the rest
    stopped = []
    mgr._hubs[("acct",)] = SimpleNamespace(stop=lambda: stopped.append(1))
    await mgr.async_close()
    assert stopped == [1]
    mgr._hubs.clear()
    await h.stop()


async def manager_corners():
    h = await _home.Home().start()
    mgr = h.mgr

    # probing a battery whose adapter has no driver to ask (one read from Home Assistant's own sensors)
    closed = []

    async def close():
        closed.append(1)
    real_make, mgr.make_adapter = mgr.make_adapter, lambda cfg: SimpleNamespace(close=close)
    assert await mgr.probe({**mgr.devices["a"], "device_id": "new", "name": "N"}) == {} and closed == [1]
    mgr.make_adapter = real_make

    # a battery with no power setpoint whose limits were not given: a per-model estimate, nothing for discharge
    real_probe, mgr.probe = mgr.probe, nothing

    async def empty(raw):
        return {}
    mgr.probe = empty
    raw = await mgr._autofill({"kind": "ecoflow_stream_ac", "name": "S"})
    assert raw["max_charge_w"] == 1200 and raw["max_discharge_w"] == 0 and raw["min_soc"] == 10, raw
    raw = await mgr._autofill({"kind": "victron_gx", "name": "G", "connection": {}})       # read-only: its map has no setpoint
    assert raw["max_discharge_w"] == 0, raw
    mgr.probe = real_probe

    # clean-ups asked for before the control loop exists: nothing to clean
    coord, mgr.coordinator = mgr.coordinator, None
    mgr._remove_entities("a")
    mgr._remove_meter_entities("m")
    mgr.coordinator = coord
    print("manager  : probe without a driver, estimated limits, clean-ups before the control loop")
    await h.stop()


async def device_lookups():
    """Older Home Assistant releases: no lookup by identifier and entry, and "connected via" given as an identifier."""
    calls = []
    reg = SimpleNamespace(async_get_device=lambda identifiers: calls.append(identifiers) or "dev")
    assert E.find_device(reg, ("homepower", "x"), "e1") == "dev" and calls == [{("homepower", "x")}]
    real, E.DeviceInfo = E.DeviceInfo, SimpleNamespace(__annotations__={})
    try:
        assert E._under_system(None, "e1") == {"via_device": ("homepower", "e1")}
    finally:
        E.DeviceInfo = real
    print("devices  : older Home Assistant lookups")


async def x1_meter_late():
    """The X1's read under way does not finish in time: the meter waits no longer and says it is waiting."""
    pending = asyncio.get_running_loop().create_future()
    drv = SimpleNamespace(client=object(), meter_wanted=False, read_pending=pending, meter_regs=None, meter_error=None)
    src = MS.X1MeterSource({"connection": {"battery": "x1"}}, lambda bid: drv)
    real, MS.READ_TIMEOUT_S = MS.READ_TIMEOUT_S, 0.01
    try:
        r = await src.read()
    finally:
        MS.READ_TIMEOUT_S = real
    assert not r.online and "waiting" in (r.error or "") and drv.meter_wanted and not pending.cancelled(), r
    pending.cancel()
    print("x1 meter : a read that does not finish in time")


async def main():
    await panel_ok()
    await coordinator_corners()
    await manager_corners()
    await device_lookups()
    await x1_meter_late()
    print("E2E LAST CORNERS OK")


asyncio.run(main())
