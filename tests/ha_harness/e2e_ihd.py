"""The IHD tab's Hildebrand Glow account in real Home Assistant, against a fake Glowmarkt API (tests/fake_glow.py): taking
over from the Hildebrand Glow (DCC) integration (its sensors keep their entity ids), the sensors' values and units, the
panel's commands, the actions, the display's MQTT feed, the grid reading, a refused login, an account that cannot be
read, and removing the account."""
import _home  # noqa: F401 - sets up the paths first
import asyncio, json, logging, time
from datetime import time as clock, timedelta
from types import SimpleNamespace
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.helpers import device_registry as dr, entity_registry as er, frame
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.util import dt as dt_util
from custom_components.homepower import binary_sensor, sensor, services, websocket_api as H
from custom_components.homepower import diagnostics, ihd_glow, sensor_ihd
from custom_components.homepower.core import ihd as core_ihd
from custom_components.homepower.core.serde import ValidationError
from custom_components.homepower.drivers import glow_api
from fake_glow import EC, EX, E, G, GC, FakeGlow


async def main():
    fake = await FakeGlow().start()
    glow_api.BASE_URL = fake.url
    import aiohttp
    from homeassistant.helpers import aiohttp_client
    session = aiohttp.ClientSession()
    aiohttp_client.async_get_clientsession = lambda hass: session     # (Home Assistant's own needs its network set-up)
    h = await _home.Home().start(batteries=())
    hass, entry, mgr, coord = h.hass, h.entry, h.mgr, h.coord
    if hasattr(frame, "async_setup"):
        frame.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    hass.config_entries._entries[entry.entry_id] = entry
    for registry in (dr, er):
        if hasattr(registry, "async_setup"):
            registry.async_setup(hass)
        if hasattr(registry, "DATA_REGISTRY") and registry.DATA_REGISTRY in hass.data:
            await registry.async_get(hass).async_load()
        else:
            await registry.async_load(hass)
    reg = er.async_get(hass)
    reloads = []
    hass.config_entries.async_schedule_reload = lambda eid: reloads.append(eid)

    async def disable(entry_id, by):          # (the real one unloads the entry through the integration loader, not set up here)
        e = hass.config_entries.async_get_entry(entry_id)
        object.__setattr__(e, "disabled_by", by)
        er.async_config_entry_disabled_by_changed(reg, e)      # as the real one does: its enabled entities marked disabled
        return True
    hass.config_entries.async_set_disabled_by = disable
    entry.runtime_data.coordinator = coord
    unloads = []
    entry.async_on_unload = unloads.append
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    services.async_register(hass)
    cmds, out = hass.data["websocket_api"], {}

    class Conn:
        user = SimpleNamespace(is_admin=True)
        def send_result(self, i, result=None): out["r"] = ("ok", json.loads(json.dumps(result, default=str)))
        def send_error(self, i, code, msg): out["r"] = ("err", code, msg)
        def async_handle_exception(self, msg, err): out["r"] = ("exc", repr(err))
    conn = Conn()

    async def call(type_, **kw):
        handler, schema = cmds[type_]
        out.pop("r", None)
        msg = {"id": 1, "type": type_, **kw}
        handler(hass, conn, msg if schema is False else schema(msg))
        for _ in range(400):
            if "r" in out:
                break
            await asyncio.sleep(0.02)
        return out.get("r")

    async def settle():
        acc = mgr.glow
        for _ in range(500):
            if acc is None or acc._task is None or acc._task.done():
                break
            await asyncio.sleep(0.02)
        coord.async_update_listeners()
        await hass.async_block_till_done()

    # ---- nothing set up yet
    r = await call("homepower/ihd")
    assert r == ("ok", {"glow": None, "glow_integration": None, "homewizard": [], "octopus": None, "n3rgy": None, "tibber": None, "geo": None}), r
    assert (await call("homepower/ihd/glow/takeover"))[0] == "err"
    assert (await call("homepower/ihd/glow/action", action="catchup"))[2] == "no Glow account is set up"
    try:
        await mgr.glow_action("nonsense")
        raise AssertionError("an unknown action must be refused")
    except ValidationError:
        pass
    mgr.start_ihd()
    assert mgr.glow is None
    real_entries = hass.config_entries.async_entries
    hass.config_entries.async_entries = lambda d=None: 1 / 0
    assert mgr.ihd_view()["glow_integration"] is None              # (only an offer: a failure to look is not shown)
    hass.config_entries.async_entries = real_entries
    print("empty    : no account, nothing to take over")

    # ---- the Glow integration, as a user has it: its entry and its sensors in the registry
    old = ConfigEntry(data={"username": fake.username, "password": fake.password}, disabled_by=None, discovery_keys={},
                      domain="hildebrandglow_dcc", entry_id="g1", minor_version=1, options={"mqtt_enabled": False},
                      pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                      title="Hildebrand Glow (DCC)", unique_id=fake.username, version=1)
    hass.config_entries._entries[old.entry_id] = old
    had = {}
    for dom, uid, oid in (("sensor", E, "smart_electricity_meter_usage_today"), ("sensor", f"{E}-rate", "smart_electricity_meter_rate"),
                          ("sensor", f"{E}-power", "smart_electricity_meter_power_now"), ("sensor", EC, "smart_electricity_meter_cost_today"),
                          ("sensor", G, "smart_gas_meter_usage_today"), ("binary_sensor", "disp1-connectivity", "glow_display_connectivity")):
        had[f"glow_{uid}"] = reg.async_get_or_create(dom, "hildebrandglow_dcc", uid, config_entry=old, suggested_object_id=oid).entity_id
    mine = reg.async_get_or_create("sensor", "homepower", f"glow_{E}", config_entry=entry, suggested_object_id="homepower_glow_usage").entity_id
    r = await call("homepower/ihd")
    assert r[1]["glow_integration"] == {"title": "Hildebrand Glow (DCC)", "entities": 6}, r

    # a login the Glow integration no longer has is not taken over
    old_data = old.data
    hass.config_entries.async_update_entry(old, data={"username": fake.username})
    assert "no login" in (await call("homepower/ihd/glow/takeover"))[2]
    hass.config_entries.async_update_entry(old, data=old_data)

    # what the user set on the Glow sensors: a name and icon on one, another disabled by them
    from homeassistant.helpers.entity_registry import RegistryEntryDisabler
    reg.async_update_entity(had[f"glow_{E}"], name="House meter", icon="mdi:home-lightning-bolt")
    reg.async_update_entity(had[f"glow_{G}"], disabled_by=RegistryEntryDisabler.USER)
    # one that cannot be moved (still loaded): removed instead, made anew under the same id
    real_move, stuck = reg.async_update_entity_platform, had[f"glow_{E}-rate"]

    def move(entity_id, *a, **kw):
        if entity_id == stuck:
            raise ValueError("Only entities that haven't been loaded can be migrated")
        return real_move(entity_id, *a, **kw)
    reg.async_update_entity_platform = move
    r = await call("homepower/ihd/glow/takeover")
    reg.async_update_entity_platform = real_move
    assert r == ("ok", {"moved": 6}), r
    assert old.disabled_by is not None and reloads == ["e1"], (old.disabled_by, reloads)
    assert not [e for e in reg.entities.values() if e.platform == "hildebrandglow_dcc"] and reg.async_get(mine) is None
    assert mgr.ihd_conf["glow"]["entity_ids"] == had and mgr.ihd_conf["glow"]["mqtt"] is False
    kept = reg.async_get(had[f"glow_{E}"])
    assert (kept.platform, kept.unique_id, kept.config_entry_id, kept.name, kept.icon, kept.disabled_by) == \
        ("homepower", f"glow_{E}", entry.entry_id, "House meter", "mdi:home-lightning-bolt", None), kept
    assert reg.async_get(had[f"glow_{G}"]).disabled_by == RegistryEntryDisabler.USER       # the user's choice stays
    reg.async_update_entity(had[f"glow_{G}"], disabled_by=None)                            # (read below)
    assert reg.async_get(stuck) is None
    assert all(reg.async_get(e).disabled_by is None for u, e in had.items() if e not in (stuck, had[f"glow_{G}"]))
    print("takeover : login kept, integration turned off, its 6 sensors moved to HomePower with their settings")

    # ---- as after the reload: the account starts, the sensors are made with the old ids
    mgr.start_ihd()
    await settle()
    acc = mgr.glow
    assert acc.status == "ok" and [m.name for m in acc.meters] == ["Smart electricity meter", "Smart gas meter"], acc.status
    elec, gas = acc.meters
    assert elec.cost_resource.id == EC and elec.export_resource.id == EX and gas.cost_resource.id == GC and gas.export_resource is None
    assert elec.serial_number == f"SER-{E}" and gas.serial_number == "GAS-EUI" and elec.mpxn == "1100" and gas.mpxn == "2200"
    assert elec.current is not None and gas.current is None and elec.meter_read is not None and [g.id for g in acc.gateways] == ["disp1"]
    platforms = {}
    for dom, mod in (("sensor", sensor), ("binary_sensor", binary_sensor)):
        p = EntityPlatform(hass=hass, logger=logging.getLogger("t"), domain=dom, platform_name="homepower", platform=None,
                           scan_interval=timedelta(seconds=30), entity_namespace=None)
        p.config_entry = entry
        _home.load_entity_names(p, dom)
        platforms[dom] = p
        await mod.async_setup_entry(hass, entry, lambda ents, p=p: hass.async_create_task(p.async_add_entities(list(ents))))
    await hass.async_block_till_done()

    def eid(uid, dom="sensor"):
        return reg.async_get_entity_id(dom, "homepower", f"glow_{uid}")

    for uid, entity_id in had.items():
        dom = entity_id.split(".")[0]
        got = reg.async_get_entity_id(dom, "homepower", uid)
        assert got == entity_id, (uid, got, entity_id)
    st = lambda u, d="sensor": hass.states.get(eid(u, d))
    assert st(E).state == "7.75" and st(E).attributes["unit_of_measurement"] == "kWh" and st(E).attributes["state_class"] == "total_increasing"
    assert st(EC).state == "3.12" and st(EC).attributes["unit_of_measurement"] == "GBP" and st(EC).attributes["last_reset"]
    assert st(EX).state == "1.2" and st(f"{E}-rate").state == "0.245" and st(f"{E}-tariff").state == "0.601"
    assert st(f"{E}-power").state == "951.0" and st(f"{E}-power").attributes["unit_of_measurement"] == "W"
    assert st(f"{E}-meterread").state == "6613.405" and st(f"{E}-meterread").attributes["unit_of_measurement"] == "kWh"     # (Wh from the API, shown in kWh)
    assert st(f"{EC}-tariff-history").state == "Fixed" and len(st(f"{EC}-tariff-history").attributes["history"]) == 3
    assert st(f"{E}-last-time").attributes["classifier"] == "electricity.consumption"
    assert st("meterpoint-1100").state == "1100" and st("meterpoint-1100").attributes["type"] == "MPAN"
    assert st("meterpoint-2200").attributes["inventory"][0]["eui"] == "GAS-EUI"
    assert st("disp1-connectivity", "binary_sensor").state == "on"
    assert st(G).attributes.get("icon") is None and st(G).state == "20.0"
    print("sensors  : usage 7.75 kWh, cost GBP 3.12, export 1.2 kWh, rate GBP 0.245, power 951 W, register in Wh, tariff, MPAN, display online")

    # ---- the grid: the display's power when nothing better is set; diagnostics carry the account without its login
    acc_view = mgr.ihd_view()["glow"]
    assert acc_view["username"] == fake.username and acc_view["meters"][0]["power_w"] == 951 and acc_view["displays"][0]["online"] is True
    assert acc_view["meters"][0]["register"] == {"value": 6613.405, "unit": "kWh"}, acc_view["meters"][0]["register"]   # (Wh from the API)
    assert coord._grid_w({}) == 951.0 and coord.grid_source == "Glow display (IHD tab)", coord.grid_source
    diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    assert diag["ihd"]["glow"]["username"] == "**REDACTED**", diag["ihd"]["glow"]["username"]
    coord._glow_at = -1e9                                          # (looked up once a minute)
    assert coord._glow().get("rate") == eid(f"{E}-rate"), coord._glow()
    print("grid     : 951 W from the display; diagnostics without the login; the rate sensor found for prices")

    # ---- the actions: from the panel and as Home Assistant actions
    n = fake.count(f"resource/{E}/catchup")
    assert await call("homepower/ihd/glow/action", action="catchup") == ("ok", {"failed": 0})
    assert fake.count(f"resource/{E}/catchup") >= n + 2           # asked, then the data read again at once
    assert await call("homepower/ihd/glow/action", action="clear_cache") == ("ok", {"failed": 0})
    assert fake.count(f"resource/{EC}/cache") == 1
    fake.status[f"resource/{EX}/cache"] = 500
    assert await call("homepower/ihd/glow/action", action="clear_cache") == ("ok", {"failed": 1})
    from homeassistant.exceptions import ServiceValidationError
    await hass.services.async_call("homepower", "glow_catchup", {}, blocking=True)
    try:
        await hass.services.async_call("homepower", "glow_clear_cache", {}, blocking=True)
        raise AssertionError("a failed clear must say so")
    except ServiceValidationError as err:
        assert "1 of the meters" in str(err), err
    fake.status.pop(f"resource/{EX}/cache")
    print("actions  : catch up and clear cache, from the panel and as actions; a failure is reported")

    # ---- the minute's timer runs its update on the event loop (a plain function would be run in a worker thread, where the
    # update it starts is dropped: "Task was destroyed but it is pending", nothing read after the first time)
    from homeassistant.core import HassJob, HassJobType
    assert HassJob(acc._tick).job_type is HassJobType.Callback

    # ---- polling: a meter whose data all fails is shown so; the power goes stale; a display goes offline
    acc._ticks = 0
    for p in (f"resource/{G}/readings", f"resource/{GC}/readings", f"resource/{G}/last-time", f"resource/{G}/catchup", f"resource/{GC}/tariff-list", f"resource/{G}/tariff", f"resource/{G}/meterread"):
        fake.status[p] = 500
    gas.daily_ok = False
    await acc.poll()
    assert gas.available is False and elec.available is True and gas.data.usage == 20.0       # the last values kept
    # ...but the panel does not call a meter with figures "no data yet" for one failed poll (as its sensors)
    shown = {m["id"]: m for m in acc.view()["meters"]}
    assert shown[G]["available"] is True and gas.data.last_time is not None, shown[G]
    had_last, gas.data.last_time = gas.data.last_time, None
    assert {m["id"]: m for m in acc.view()["meters"]}[G]["available"] is False                 # never read: no data yet
    gas.data.last_time = had_last
    for p in list(fake.status):
        fake.status.pop(p)
    fake.status[f"resource/{E}/current"] = 500
    await acc.poll()
    assert elec.power_ok is False
    fake.status.pop(f"resource/{E}/current")
    fake.junk.add(f"resource/{E}/last-time")
    acc._ticks = 0
    await acc.poll()                                               # an answer that is not JSON costs that call only
    fake.junk.discard(f"resource/{E}/last-time")
    elec.power.timestamp = dt_util.utcnow() - timedelta(minutes=11)
    acc.last_seen["disp1"] = dt_util.utcnow() - timedelta(minutes=11)
    coord.async_update_listeners()
    await hass.async_block_till_done()
    assert st(f"{E}-power").state == "unavailable" and st("disp1-connectivity", "binary_sensor").state == "off"
    assert acc.power_w() is None and acc.gateway_online("nobody") is None
    elec.power.units = "kW"                                       # a unit other than the one set up: not shown
    elec.power.timestamp = dt_util.utcnow()
    coord.async_update_listeners()
    await hass.async_block_till_done()
    assert st(f"{E}-power").state == "unknown", st(f"{E}-power").state
    elec.power.units = "W"
    elec.data.meter_read = glow_api.CurrentReading(dt_util.utcnow(), 6.6, "kWh")      # the register's unit changed: held back
    coord.async_update_listeners()
    await hass.async_block_till_done()
    assert st(f"{E}-meterread").state == "unknown"
    # the meter points are read again in a new half-hour window
    acc.points_ok = False
    fake.points[0]["isVerified"] = False
    await acc.poll()
    assert acc.meter_points[0].point.is_verified is False
    # they could not be listed when the account was read: tried again in the next half-hour window, not only after a restart
    had_points = len(acc.meter_points)
    fake.status["user/verification/status"] = 500
    acc.meter_points = await acc._discover_meter_points()
    assert acc.meter_points == [] and acc.points_found is False
    fake.status.pop("user/verification/status")
    real_window = ihd_glow.ihd.current_window
    ihd_glow.ihd.current_window = lambda now: None                  # outside a window: not yet
    await acc.poll()
    assert acc.meter_points == []
    ihd_glow.ihd.current_window = lambda now: ("w", 1, 1)
    await acc.poll()
    ihd_glow.ihd.current_window = real_window
    assert len(acc.meter_points) == had_points and acc.points_found and acc.points_ok and elec.mpxn == "1100", acc.meter_points
    # a display whose status failed for a moment (500) when the account was read: asked again next half hour, not dropped (#244)
    fake.status["device/disp1/status"] = 500
    logged: list = []
    keep_log, ihd_glow._LOGGER.log = ihd_glow._LOGGER.log, lambda level, *a: logged.append(level)
    acc.gateways = await acc._discover_gateways()
    assert logged == [10], logged                                    # asked again by itself: nobody need know yet (#1270)
    assert acc.gateways == [] and [d.id for d in acc.gateways_retry or []] == ["disp1"], acc.gateways_retry
    ihd_glow.ihd.current_window = lambda now: ("w", 1, 1)
    acc._gw_window = ("w", 1, 1)
    await acc.poll()                                                 # the same window: not yet
    assert acc.gateways == []
    ihd_glow.ihd.current_window = lambda now: ("w", 2, 1)
    await acc.poll()                                                 # still failing: kept to ask again
    assert acc.gateways == [] and [d.id for d in acc.gateways_retry or []] == ["disp1"]
    ihd_glow.ihd.current_window = lambda now: ("w", 2, 2)
    await acc.poll()
    assert logged == [10, 30, 10], logged                            # still failing: a warning, once
    ihd_glow._LOGGER.log = keep_log
    fake.status.pop("device/disp1/status")
    ihd_glow.ihd.current_window = lambda now: ("w", 3, 1)
    await acc.poll()
    assert [g.id for g in acc.gateways] == ["disp1"] and acc.gateways_retry == [], acc.gateways
    fake.status["device"] = 500                                      # the device list itself failed: listed again
    acc.gateways = await acc._discover_gateways()
    assert acc.gateways == [] and acc.gateways_retry is None
    await acc.poll()                                                 # still the same window
    assert acc.gateways == []
    fake.status.pop("device")
    ihd_glow.ihd.current_window = lambda now: ("w", 4, 1)
    await acc.poll()
    assert [g.id for g in acc.gateways] == ["disp1"] and acc.gateways_retry == [], acc.gateways
    fake.status["device/disp1/status"] = 404                         # an answer that it has none: not asked again
    acc.gateways = await acc._discover_gateways()
    assert acc.gateways == [] and acc.gateways_retry == []
    fake.status.pop("device/disp1/status")
    right, fake.password = fake.password, "changed"                 # a refused login is never taken for a passing failure
    fake.tokens.clear()
    try:
        await acc._discover_gateways()
        raise AssertionError("a refused login must stop the account")
    except glow_api.GlowAuthError:
        pass
    fake.password = right
    ihd_glow.ihd.current_window = real_window
    acc.gateways = await acc._discover_gateways()
    print("polling  : failures keep the last values; stale power and a silent display shown so; meter points re-read")

    # ---- the login refused later: the account stops asking until it is entered again
    fake.password = "changed"
    fake.tokens.clear()
    await acc.poll()
    assert acc.status == "auth_failed", acc.status
    n = len(fake.calls)
    acc._tick()
    assert len(fake.calls) == n, "a refused login is not tried every minute"
    try:
        await acc.action("catchup")
        raise AssertionError("refused")
    except glow_api.GlowAuthError:
        pass
    r = await call("homepower/ihd/glow/save", username=fake.username, password="wrong")
    assert r[0] == "err" and "refused" in r[2], r
    fake.password = "secret"
    r = await call("homepower/ihd/glow/save", username=f" {fake.username} ")      # the kept password, same user
    assert r[0] == "ok" and r[1]["glow"]["status"] == "starting", r
    await settle()
    assert mgr.glow.status == "ok" and mgr.glow is not acc
    acc = mgr.glow
    for bad in ({"username": ""}, {"username": "x@y.z"}, {"username": fake.username, "password": "p", "prefix": "a+b"}):
        r = await call("homepower/ihd/glow/save", **bad)
        assert r[0] == "err", (bad, r)
    fake.status["auth"] = 500
    r = await call("homepower/ihd/glow/save", username=fake.username, password="secret")
    assert "could not reach" in r[2], r
    fake.status.pop("auth")
    real_auth = glow_api.GlowApiClient.authenticate          # Hildebrand not reachable at all: said once, not twice

    async def unreachable(self):
        raise glow_api.GlowConnectionError("could not reach Hildebrand: Cannot connect to host")
    glow_api.GlowApiClient.authenticate = unreachable
    r = await call("homepower/ihd/glow/save", username=fake.username, password="secret")
    glow_api.GlowApiClient.authenticate = real_auth
    assert r[0] == "err" and r[2].count("could not reach") == 1, r
    print("login    : refused later -> stops asking; saved again (password kept); wrong, empty and bad prefixes refused")

    # ---- an account that cannot be read: tried again in 5 minutes
    fake.status["virtualentity"] = 503
    mgr.start_ihd()
    await settle()
    acc = mgr.glow
    assert acc.status == "error" and not acc.ready and acc._next_try is not None
    acc._tick()                                                     # not yet due
    fake.status.pop("virtualentity")
    acc._next_try = 0.0
    acc._tick()
    await settle()
    assert acc.ready and acc.status == "ok"
    acc._tick()                                                     # ready: a poll
    acc._tick()                                                     # (one running: not started twice)
    await settle()
    try:
        await ihd_glow.GlowAccount(hass, {"username": "u", "password": "p"}).action("catchup")
        raise AssertionError("not read yet")
    except glow_api.GlowError:
        pass
    # a home the API never serves is skipped, an outage is not; optional calls that fail are left out
    fake.homes = [{"veId": "gone"}, {"veId": "ve1"}]
    fake.status["virtualentity/gone/resources"] = 404
    fake.status[f"device/resource/{E}"] = 500
    fake.status["device"] = 404
    fake.junk.add(f"resource/{E}/first-time")
    mgr.start_ihd()
    await settle()
    assert len(mgr.glow.meters) == 2 and mgr.glow.gateways == [] and mgr.glow.meters[0].serial_number is None
    # the first power read failing for a passing reason: tried again each poll, not ruled out (#240); "none" rules it out
    fake.status[f"resource/{E}/current"] = 500
    mgr.start_ihd()
    await settle()
    el0 = next(m for m in mgr.glow.meters if m.is_electricity)
    assert el0.current is None and el0.power_retry
    await mgr.glow.poll()
    assert el0.current is None and el0.power_retry                      # (still failing: logged once)
    fake.status.pop(f"resource/{E}/current")
    await mgr.glow.poll()
    assert el0.current is not None and not el0.power_retry and mgr.glow.power_w() is not None
    fake.status[f"resource/{E}/current"] = 404
    mgr.start_ihd()
    await settle()
    el0 = next(m for m in mgr.glow.meters if m.is_electricity)
    assert el0.current is None and not el0.power_retry
    fake.status.pop(f"resource/{E}/current")
    async def raises(err):
        raise err
    assert await ihd_glow._probe(raises(ValueError("junk")), "read it") is None          # (an answer not shaped as documented)
    real_current = mgr.glow.client.get_current
    mgr.glow.client.get_current = lambda rid: raises(glow_api.GlowAuthError("refused"))
    try:
        await mgr.glow._probe_power(el0)
        raise AssertionError("a refused login is not a passing failure")
    except glow_api.GlowAuthError:
        pass
    mgr.glow.client.get_current = real_current
    fake.status["virtualentity/gone/resources"] = 500
    mgr.start_ihd()
    await settle()
    assert mgr.glow.status == "error"
    fake.status.clear(); fake.junk.clear(); fake.homes = [{"veId": "ve1", "name": "Home"}]
    fake.password, fake.tokens = "secret", set()
    fake.status["auth"] = 401
    mgr.start_ihd()
    await settle()
    assert mgr.glow.status == "auth_failed"
    fake.status.clear()
    print("account  : unreadable -> retried; a home never served skipped; a refused login at start stops it")

    # ---- the display's MQTT feed (switching it on reloads HomePower to make the sensors from it)
    reloads.clear()
    fake.power_units = "kWh"                                          # (no display seen by the API: no power sensor from it)
    r = await call("homepower/ihd/glow/save", username=fake.username, password="secret", mqtt=True, prefix="glow")
    assert r[0] == "ok" and reloads == ["e1"] and mgr.glow is None, (r, reloads)
    for p in platforms.values():                                    # as a reload does
        await p.async_reset()
    while unloads:
        unloads.pop()()
    mgr.ihd_gen += 1
    mgr.start_ihd()
    await settle()
    acc = mgr.glow
    assert acc.mqtt_mode and acc.meters[0].name == "Home smart electricity meter" and acc.meters[0].current is None
    acc.meters[0].data.usage_day = dt_util.now().date()                 # (the API's day total is today's: after 01:05)
    acc.meters[0].data.usage = 3.5                                      # (the DCC's half hours: behind the display)
    gas_reg = reg.async_get_or_create("sensor", "homepower", f"glow_{G}-meterread", original_device_class="energy")
    for dom, mod in (("sensor", sensor), ("binary_sensor", binary_sensor)):
        p = platforms[dom]
        await mod.async_setup_entry(hass, entry, lambda ents, p=p: hass.async_create_task(p.async_add_entities(list(ents))))
    await hass.async_block_till_done()
    coord.async_update_listeners()
    await hass.async_block_till_done()
    # nothing from the display yet: today's usage and the rates from Hildebrand's API meanwhile; no power (no display there)
    assert st(f"{E}-power").state == "unavailable" and st(E).state == "3.5" and st(f"{E}-rate").state == "0.245", st(E).state
    assert mgr.ihd_view()["glow"]["meters"][0]["source"] == "api"
    now = dt_util.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    elec_msg = {"electricitymeter": {"timestamp": now, "energy": {"export": {"cumulative": 3.0, "units": "kWh"},
                "import": {"cumulative": 6620.5, "day": 4.25, "units": "kWh", "mpan": "1100", "supplier": "ABC",
                           "price": {"unitrate": 0.2451, "standingcharge": 0.6012}}}, "power": {"value": 1.234, "units": "kW"}}}
    gas_msg = {"gasmeter": {"timestamp": now, "energy": {"import": {"cumulative": 900.0, "day": 2.0, "units": "kWh", "mprn": "2200",
               "cumulativevol": 81.5, "cumulativevolunits": "m3", "price": {"unitrate": 0.06, "standingcharge": 0.3}}}}}
    coord.glow_local.on_mqtt("glow/disp1/SENSOR/electricitymeter", json.dumps(elec_msg))
    coord.glow_local.on_mqtt("glow/disp1/SENSOR/gasmeter", json.dumps(gas_msg).encode())
    for topic, payload in (("glow/disp1/SENSOR/other", "{}"), ("other/disp1/SENSOR/gasmeter", json.dumps(gas_msg)),
                           ("glow/disp1/SENSOR/gasmeter", "not json"), ("glow/disp1/SENSOR/gasmeter", json.dumps({"x": 1})),
                           ("glow/d2/SENSOR/electricitymeter", json.dumps({"electricitymeter": {"energy": "x"}}))):
        coord.glow_local.on_mqtt(topic, payload)
    coord.glow_local.on_mqtt("glow/disp1/SENSOR/electricitymeter", json.dumps(elec_msg))     # (the empty one above cleared the power)
    coord.async_update_listeners()
    await hass.async_block_till_done()
    assert acc.mqtt_messages == 4, acc.mqtt_messages
    assert st(E).state == "4.25" and st(f"{E}-rate").state == "0.2451" and st(f"{E}-tariff").state == "0.6012"
    assert st(f"{E}-power").state == "1234.0" and st(f"{E}-meterread").state == "6620.5", (st(f"{E}-power").state, st(f"{E}-meterread").state)
    assert st(f"{G}-meterread").state == "900.0" and st(f"{G}-meterread").attributes["unit_of_measurement"] == "kWh"   # stays energy
    assert reg.async_get(eid(f"{E}-export-meterread")).disabled_by is not None                                         # opt-in
    assert coord._grid_w({}) == 1234.0
    stale = json.loads(json.dumps(elec_msg))                          # the broker's retained copy, an hour old: left out
    stale["electricitymeter"]["timestamp"] = (dt_util.utcnow() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stale["electricitymeter"]["power"]["value"] = 9.9
    coord.glow_local.on_mqtt("glow/disp1/SENSOR/electricitymeter", json.dumps(stale))
    assert acc.meters[0].mqtt.power == 1.234 and coord._grid_w({}) == 1234.0, acc.meters[0].mqtt.power
    v = mgr.ihd_view()["glow"]
    assert v["meters"][0]["register"] == {"value": 6620.5, "unit": "kWh"} and v["meters"][1]["register"] == {"value": 81.5, "unit": "m³"}
    assert v["meters"][0]["rate"] == 0.2451 and v["meters"][0]["usage_kwh"] == 4.25 and v["meters"][0]["supplier"] == "ABC"
    two = [m for m in acc.meters if m.is_electricity][0]
    acc.meters.append(ihd_glow.GlowMeter(resource=two.resource, home=two.home, mpxn="9"))          # two electricity meters
    coord.glow_local.on_mqtt("glow/d3/SENSOR/electricitymeter", json.dumps({"electricitymeter": {"energy": {"import": {"mpan": "7"}}}}))
    coord.glow_local.on_mqtt("glow/d3/SENSOR/electricitymeter", json.dumps({"electricitymeter": {"energy": {"import": {"mpan": "7"}}}}))
    assert acc.mqtt_unroutable == {"glow/d3/SENSOR/electricitymeter"}
    acc.meters.pop()
    acc.mqtt_mode = False
    coord.glow_local.on_mqtt("glow/disp1/SENSOR/electricitymeter", json.dumps(elec_msg))
    acc.mqtt_mode = True
    acc.meters[0].mqtt.power = None
    assert acc._meter_power_w(acc.meters[0]) is None
    del gas_reg
    print("mqtt     : the display's feed: usage 4.25 kWh, rate, standing charge, 1234 W, registers (gas kept in kWh), export opt-in")

    # ---- the feed goes quiet: Hildebrand's API stands in (usage never falls within the day); back when it sends again
    settled, core_ihd.DAY_RESET_GRACE = core_ihd.DAY_RESET_GRACE, clock(0)      # (whatever the time these checks run at)
    el = acc.meters[0]
    coord.glow_local.on_mqtt("glow/disp1/SENSOR/electricitymeter", json.dumps(elec_msg))
    coord.async_update_listeners(); await hass.async_block_till_done()
    assert acc.feed_live(el) and st(E).state == "4.25" and mgr.ihd_view()["glow"]["meters"][0]["source"] == "mqtt"
    el.mqtt.received = dt_util.utcnow() - timedelta(minutes=6)
    el.data.usage, el.data.usage_day = 5.5, dt_util.now().date()
    el.current = el.power = glow_api.CurrentReading(dt_util.utcnow(), 0.8, "kW")       # the display's power through the API
    coord.async_update_listeners(); await hass.async_block_till_done()
    assert not acc.feed_live(el) and st(E).state == "5.5" and st(f"{E}-power").state == "800.0", (st(E).state, st(f"{E}-power").state)
    assert st(f"{E}-rate").state == "0.245" and st(f"{E}-meterread").state == "6620.5"     # the register keeps the feed's last
    assert acc.power_w()[0] == 800.0 and mgr.ihd_view()["glow"]["meters"][0]["source"] == "api"      # (the account's own figure)
    assert mgr.ihd_view()["glow"]["meters"][0]["power_w"] == 800
    el.data.usage = 3.0                                               # the DCC behind what was shown: never shown falling
    coord.async_update_listeners(); await hass.async_block_till_done()
    assert st(E).state == "5.5", st(E).state
    el.data.usage_day = dt_util.now().date() - timedelta(days=1)     # (before 01:05: yesterday's total, not shown as today's)
    el.data.rates = None
    el.power = glow_api.CurrentReading(dt_util.utcnow() - timedelta(minutes=11), 0.8, "kW")
    coord.async_update_listeners(); await hass.async_block_till_done()
    # no today's figure from the API: the feed's last day total (held at what was shown); the API's power old: the feed's last
    assert st(E).state == "5.5" and st(f"{E}-rate").state == "0.2451" and st(f"{E}-power").state == "1234.0", (st(E).state, st(f"{E}-rate").state, st(f"{E}-power").state)
    assert acc.power_w()[0] == 1234.0
    el.mqtt.received = dt_util.utcnow() - timedelta(days=1)          # the feed's last total from another day: not today's
    coord.async_update_listeners(); await hass.async_block_till_done()
    assert st(E).state == "unavailable" and st(f"{E}-power").state == "unavailable" and acc.power_w() is None
    real_acc = mgr.glow
    mgr.glow = None                                                   # (no account: nothing to stand in)
    assert st(E) is not None and sensor_ihd.GlowMeterSensor._fallback(next(e for e in platforms["sensor"].entities.values()
                                                                             if e.unique_id == f"glow_{E}"), el) is None
    mgr.glow = real_acc
    el.current = el.power = None
    coord.glow_local.on_mqtt("glow/disp1/SENSOR/electricitymeter", json.dumps(elec_msg))   # sends again
    coord.async_update_listeners(); await hass.async_block_till_done()
    assert acc.feed_live(el) and st(f"{E}-power").state == "1234.0" and coord._grid_w({}) == 1234.0
    # the register is written once a minute (#794); one that comes back, or falls, at once
    reg_e = next(e for e in platforms["sensor"].entities.values() if e.unique_id == f"glow_{E}-meterread")
    reg_e._written, was = None, el.mqtt.import_cumulative

    async def register(v):
        el.mqtt.import_cumulative = v
        coord.async_update_listeners(); await hass.async_block_till_done()
        return st(f"{E}-meterread").state
    assert [await register(v) for v in (7000.0, 7000.5, 7001.0)] == ["7000.0"] * 3
    reg_e._written = (reg_e._written[0] - 61, 7000.0)
    assert [await register(v) for v in (7001.5, 7002.0, 6999.0)] == ["7001.5", "7001.5", "6999.0"]
    await register(was)
    # after a restart, what was shown before it is kept to (#793)
    again = sensor_ihd.GlowMeterSensor(coord, el, "usage", "again", True)
    again.hass = hass
    kept = [SimpleNamespace(native_value=99.0), SimpleNamespace(last_updated=dt_util.utcnow())]

    async def last_data():
        return kept[0]

    async def last_state():
        return kept[1]
    again.async_get_last_sensor_data, again.async_get_last_state = last_data, last_state
    await again.async_added_to_hass()
    assert again.native_value == 99.0, again.native_value
    again._shown, kept[0] = None, None                                 # (nothing kept)
    await again.async_added_to_hass()
    assert again._shown is None and again.native_value == 4.25
    for stop in again._on_remove or []:
        stop()
    core_ihd.DAY_RESET_GRACE = settled
    print("quiet    : feed silent -> usage 5.5 kWh, rate and 800 W from the API; usage never falls; back on the feed")

    # ---- corners: the display's power only while fresh; sensors whose meter is gone; answers not as documented
    q = acc.meters[0].mqtt
    q.power = 1.0
    assert acc.power_w()[0] == 1000.0
    q.received = dt_util.utcnow() - timedelta(minutes=11)
    assert acc.power_w() is None
    ghost = sensor_ihd.GlowMeterSensor(coord, acc.meters[0], "usage", "ghost", True)
    ghost._rid = "nobody"
    assert ghost.native_value is None and ghost.available is False and ghost.last_reset is None and ghost.extra_state_attributes is None
    waiting = sensor_ihd.GlowMeterSensor(coord, acc.meters[1], "rate", "w", True)
    acc.meters[1].mqtt, acc.meters[1].data.rates = None, None           # (no feed, nor rates from the API)
    assert waiting.native_value is None
    tariff = sensor_ihd.GlowMeterSensor(coord, acc.meters[0], "tariff", "t", True)
    acc.meters[0].data.tariff_history = []
    assert tariff.extra_state_attributes == {}
    point = sensor_ihd.GlowMeterPointSensor(coord, "nowhere", "mpxn", None)
    assert point.extra_state_attributes is None and point.native_value is None
    made_s, made_b = sensor_ihd.ihd_sensors, binary_sensor.ihd_binary_sensors       # a sensor failing to be made never stops the cycle
    sensor_ihd.ihd_sensors = binary_sensor.ihd_binary_sensors = lambda coord, made: 1 / 0
    coord.async_update_listeners()
    sensor_ihd.ihd_sensors, binary_sensor.ihd_binary_sensors = made_s, made_b
    listener = coord.glow_local.listener
    coord.glow_local.listener = lambda topic, payload: 1 / 0         # nor the grid reading from the feed
    coord.glow_local.on_mqtt("glow/disp1/SENSOR/electricitymeter", json.dumps(elec_msg))
    coord.glow_local.listener = listener
    fake.register_units = "ft3"
    rd = ihd_glow.GlowMeter(resource=glow_api.Resource("r", "gas.consumption", "g", "m3"), home=acc.meters[0].home,
                            meter_read=glow_api.CurrentReading(dt_util.utcnow(), 1.0, "ft3"))
    assert sensor_ihd.GlowMeterSensor(coord, rd, "meter_reading", "r", False).native_unit_of_measurement == "ft³"
    rd.data.meter_read = rd.meter_read
    assert acc._register(rd) == {"value": 1.0, "unit": "ft3"}                       # a volume is shown as given
    rd.data.meter_read = None
    assert acc._register(rd) is None                                                # no register read: none shown
    rd.meter_read = glow_api.CurrentReading(dt_util.utcnow(), 1.0, "litres")
    assert sensor_ihd.GlowMeterSensor(coord, rd, "meter_reading", "r", False).native_unit_of_measurement == "m³"   # the resource's
    fake.register_units = "Wh"
    acc.ready, acc.status = False, "error"
    assert (await call("homepower/ihd/glow/action", action="catchup"))[2] == "the account is not read yet"
    acc.ready, acc.status = True, "ok"
    fake.readings[E] = [["not a time", 1.0]]                    # an answer not shaped as documented: that call only
    acc.mqtt_mode, acc.meters[0].daily_ok = False, False
    acc._ticks = 0
    await acc.poll()
    assert acc.status == "ok"
    acc.mqtt_mode = True
    fake.readings[E] = [[0, 7.5]]
    print("corners  : stale display power, sensors of a meter gone, odd answers, units from the resource")

    # ---- a feed prefix of more than one level ("home/glow"): glow_local's +/+/SENSOR/+ misses it, the account listens itself
    from homeassistant.components import mqtt as _mqtt
    subs, real_sub = [], _mqtt.async_subscribe

    async def fake_sub(hass_, topic, cb, qos=0):
        await asyncio.sleep(0)                                         # (a real subscription waits on the broker)
        if not subs:
            subs.append(None)
            raise RuntimeError("broker not ready")                   # the first try fails: tried again next minute
        subs.append((topic, cb))
        return lambda: subs.append("unsub")
    _mqtt.async_subscribe = fake_sub
    had_mqtt = "mqtt" in hass.config.components
    if had_mqtt:
        hass.config.components.remove("mqtt")
    conf = {"username": fake.username, "password": "secret", "mqtt": True, "prefix": "home/glow"}
    assert ihd_glow.GlowAccount(hass, {**conf, "prefix": "glow"})._own_topic() is None              # one level: glow_local's
    deep = ihd_glow.GlowAccount(hass, conf)
    deep.start()                                                       # no MQTT yet: nothing tried
    await hass.async_block_till_done()
    assert subs == []
    hass.config.components.add("mqtt")
    deep._tick()
    await hass.async_block_till_done()
    assert subs == [None] and deep._mqtt_unsub is None and not deep._mqtt_trying
    deep._tick()
    await hass.async_block_till_done()
    assert subs[-1][0] == "home/glow/+/SENSOR/+", subs
    for _ in range(500):
        if deep.ready:
            break
        await asyncio.sleep(0.02)
    subs[-1][1](type("Msg", (), {"topic": "home/glow/disp1/SENSOR/electricitymeter", "payload": json.dumps(elec_msg)})())
    assert deep.mqtt_messages == 1 and deep.meters[0].mqtt.power == 1.234
    deep.stop()
    assert subs[-1] == "unsub" and deep._mqtt_unsub is None
    late = ihd_glow.GlowAccount(hass, conf)
    n = len(subs)
    late.start()
    late.stop()                                                        # stopped while subscribing: let go at once
    for _ in range(200):
        if len(subs) >= n + 2:
            break
        await asyncio.sleep(0.01)
    assert subs[n][0] == "home/glow/+/SENSOR/+" and subs[n + 1:] == ["unsub"] and late._mqtt_unsub is None, subs[n:]
    _mqtt.async_subscribe = real_sub
    if not had_mqtt:
        hass.config.components.remove("mqtt")
    print("prefix   : a two-level MQTT prefix is listened on as home/glow/+/SENSOR/+, retried until MQTT is there")

    # ---- a probe that finds the login refused, or a power answer not as documented, at the start
    orig = fake._answer
    def refuse(path, req):
        if path.startswith("device/resource/"):
            fake.tokens.clear(); fake.password = "now-wrong"
        return orig(path, req)
    fake._answer = refuse
    mgr.ihd_conf["glow"]["mqtt"] = False
    mgr.start_ihd()
    await settle()
    assert mgr.glow.status == "auth_failed", mgr.glow.status
    fake._answer, fake.password = orig, "secret"
    fake.power, fake.power_units = [["x", 5]], "W"
    mgr.start_ihd()
    await settle()
    assert mgr.glow.status == "ok" and mgr.glow.meters[0].current is None
    fake.power = [[int(time.time()), 951]]
    mgr.ihd_conf["glow"]["mqtt"] = True
    mgr.start_ihd()
    await settle()

    # ---- removed: the sensors and devices go, a new login makes them again
    r = await call("homepower/ihd/glow/remove")
    assert r == ("ok", {"glow": None, "glow_integration": None, "homewizard": [], "octopus": None, "n3rgy": None, "tibber": None, "geo": None}), r
    assert not [e for e in reg.entities.values() if str(e.unique_id).startswith("glow_")] and mgr.glow is None
    assert not [d for d in dr.async_entries_for_config_entry(dr.async_get(hass), "e1") if any(str(i).startswith("glow_") for _, i in d.identifiers)]
    assert "glow" not in mgr.ihd_conf
    try:
        await hass.services.async_call("homepower", "glow_catchup", {}, blocking=True)
        raise AssertionError("no account: the action says so")
    except ServiceValidationError as err:
        assert "no Glow account" in str(err), err
    await mgr.save_glow({"username": fake.username, "password": "secret"})
    await settle()
    coord.async_update_listeners()
    await hass.async_block_till_done()
    assert eid(E) is not None
    print("remove   : sensors and devices gone; added again, they come back")

    # ---- the stored login survives a restart (and is not in the backup copy)
    from custom_components.homepower.manager import HomePowerManager
    await mgr._save()
    m2 = HomePowerManager(hass)
    await m2.async_load()
    assert m2.ihd_conf["glow"]["username"] == fake.username and "glow" not in json.dumps(mgr.export_all({}))
    m2.start_ihd()                                                     # (no coordinator: the account still starts)
    m2.stop_ihd()
    await mgr.async_close()
    assert mgr.glow is None
    await session.close()
    await fake.stop()
    print("E2E IHD OK")


asyncio.run(main())
