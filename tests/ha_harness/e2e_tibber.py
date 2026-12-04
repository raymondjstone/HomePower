"""A Tibber Pulse in real Home Assistant, against a fake bridge (SML frames as a meter sends them, built with the unit
tests' encoder): adding it (refused: a bad address or password, refused by the bridge, its web server off, no frame), the
sensors and the grid reading, the bridge going quiet, the password refused later, moving to another bridge, diagnostics
without its address or password, the settings kept over a restart, and removing it."""
import _home  # noqa: F401 - sets up the paths first
import asyncio, json, logging, sys, time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from homeassistant.config_entries import ConfigEntries
from homeassistant.helpers import device_registry as dr, entity_registry as er, frame as ha_frame
from homeassistant.helpers.entity_platform import EntityPlatform
from custom_components.homepower import diagnostics, ihd_tibber, sensor, websocket_api as H
from custom_components.homepower.core import tibber as tb
from custom_components.homepower.drivers import tibber_api as A

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_tibber import entry as obis, frame  # noqa: E402 - the unit tests' SML encoder

PW = "1A2B-3C4D"
FRAMES = {"bridge": frame(obis(tb.IMPORT, 30, 0, 12_345_678), obis(tb.EXPORT, 30, 0, 9_000), obis(tb.POWER, 27, 0, 812),
                          obis(tb.PHASES[1], 27, 0, 400), obis(tb.PHASES[2], 27, 0, 412)),
          "bridge2": frame(obis(tb.POWER, 27, 0, -150), obis(tb.IMPORT, 30, 0, 1000)),
          "off": tb.TibberError("the bridge's web server is not switched on (see the README: webserver_force_enable)"),
          "empty": b"<html></html>"}
ASKED = []


async def f_frame(self):
    ASKED.append((self.host, self.password, self.node))
    if self.password != PW:
        raise A.TibberAuthError("the bridge refused the password (the one printed on the bridge, like AD56-54BA)")
    got = FRAMES.get(self.host, tb.TibberError(f"could not reach {self.host}"))
    if isinstance(got, Exception):
        raise got
    return got


A.TibberBridgeClient.frame = f_frame


async def main():
    from homeassistant.helpers import aiohttp_client
    aiohttp_client.async_get_clientsession = lambda hass: SimpleNamespace()
    h = await _home.Home().start(batteries=())
    hass, entry, mgr, coord = h.hass, h.entry, h.mgr, h.coord
    if hasattr(ha_frame, "async_setup"):
        ha_frame.async_setup(hass)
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
    entry.runtime_data.coordinator = coord
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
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
        for _ in range(500):
            if "r" in out:
                break
            await asyncio.sleep(0.02)
        return out.get("r")

    async def settle():
        for _ in range(500):
            if mgr.tibber is None or not mgr.tibber._busy:
                break
            await asyncio.sleep(0.01)
        await hass.async_block_till_done()
        coord.async_update_listeners()
        await hass.async_block_till_done()

    # ---- refused
    assert (await call("homepower/ihd"))[1]["tibber"] is None
    assert "IP address" in (await call("homepower/ihd/tibber/save", host="http://x/", password=PW))[2]
    assert "printed on the bridge" in (await call("homepower/ihd/tibber/save", host="bridge", password="nope"))[2]
    assert "printed on the bridge" in (await call("homepower/ihd/tibber/save", host="bridge"))[2]            # (none kept)
    assert "refused the password" in (await call("homepower/ihd/tibber/save", host="bridge", password="AAAA-BBBB"))[2]
    assert "web server is not switched on" in (await call("homepower/ihd/tibber/save", host="off", password=PW))[2]
    assert "no SML frame" in (await call("homepower/ihd/tibber/save", host="empty", password=PW))[2]
    assert "1 to 25" in str(await _err(mgr.save_tibber({"host": "bridge", "password": PW, "node": 30})))
    assert mgr.tibber is None and "tibber" not in mgr.ihd_conf
    print("refused  : URL, bad password, refused, web server off, no frame, node 30")

    # ---- added: read at once, then every few seconds
    r = await call("homepower/ihd/tibber/save", host="bridge", password=PW)
    assert r[0] == "ok", r
    assert mgr.ihd_conf["tibber"] == {"host": "bridge", "password": PW, "node": 1}
    await settle()
    p = mgr.tibber
    assert p.reading.power_w == 812 and p.reading.import_kwh == 12345.678 and p.fresh() and p.uid == "bridge_1"
    v = (await call("homepower/ihd"))[1]["tibber"]
    assert v["online"] and v["reading"]["export_kwh"] == 9.0 and "password" not in v, v
    print("added    : 812 W, 12345.678 kWh in, 9 kWh out")

    # ---- sensors
    plat = EntityPlatform(hass=hass, logger=logging.getLogger("t"), domain="sensor", platform_name="homepower", platform=None,
                          scan_interval=timedelta(seconds=30), entity_namespace=None)
    plat.config_entry = entry
    _home.load_entity_names(plat, "sensor")
    await sensor.async_setup_entry(hass, entry, lambda ents: hass.async_create_task(plat.async_add_entities(list(ents))))
    await settle()

    def eid(key, uid="bridge_1"):
        return reg.async_get_entity_id("sensor", "homepower", f"tibber_{uid}_{key}")

    st = lambda k, u="bridge_1": hass.states.get(eid(k, u))
    assert st("power").state == "812.0" and st("import").state == "12345.678" and st("export").state == "9.0"
    assert st("import").attributes["state_class"] == "total_increasing" and st("power").attributes["unit_of_measurement"] == "W"
    assert reg.async_get(eid("power_l1")).disabled_by is not None and eid("power_l3") is None
    assert reg.async_get(eid("power_l2")).original_name == "Power phase 2"
    print("sensors  : power, import, export; phases made but off")

    # ---- the grid reading (after a P1 meter, before an Octopus Home Mini)
    assert coord._grid_w({}) == 812 and coord.grid_source == "Tibber Pulse (IHD tab)", coord.grid_source
    print("grid     : 812 W from the Tibber Pulse")

    # ---- quiet: power unavailable and not the grid; registers kept; an error said once
    FRAMES["bridge"] = tb.TibberError("no answer from bridge")
    await p.poll()
    await p.poll()
    p.at = time.monotonic() - 60
    await settle()
    assert st("power").state == "unavailable" and st("import").state == "12345.678" and coord._grid_w({}) is None
    assert p.error == "no answer from bridge" and p.power_w() is None
    from homeassistant.core import HassJob, HassJobType
    assert HassJob(p._tick).job_type is HassJobType.Callback
    p._busy = True
    n = len(ASKED)
    p._tick()
    assert len(ASKED) == n
    p._busy = False
    print("quiet    : power unavailable, registers kept")

    # ---- moved to another bridge (password kept): the old sensors go, new ones come
    r = await call("homepower/ihd/tibber/save", host="bridge2", node=1)
    assert r[0] == "ok" and mgr.ihd_conf["tibber"]["password"] == PW, r
    await settle()
    assert eid("power") is None and st("power", "bridge2_1").state == "-150.0" and coord._grid_w({}) == -150
    r = await call("homepower/ihd/tibber/save", host="bridge2", password=PW)          # (the same bridge: nothing removed)
    await settle()
    assert eid("power", "bridge2_1") is not None
    print("moved    : another bridge; its sensors anew")

    # ---- the password refused later: not asked again
    p = mgr.tibber
    p.client.password = "XXXX-XXXX"
    await p.poll()
    assert p.auth_failed and (await call("homepower/ihd"))[1]["tibber"]["auth_failed"]
    n = len(ASKED)
    p._tick()
    assert len(ASKED) == n

    # ---- diagnostics: no address or password; kept over a restart, not in the backup copy
    diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag, default=str)
    assert "bridge2" not in text and PW not in text and diag["ihd"]["tibber"]["host"] == "**REDACTED**", diag["ihd"]["tibber"]
    from custom_components.homepower.manager import HomePowerManager
    await mgr._save()
    m2 = HomePowerManager(hass)
    await m2.async_load()
    assert m2.ihd_conf["tibber"]["password"] == PW and PW not in json.dumps(mgr.export_all({}))
    assert m2.ihd_view()["tibber"]["online"] is False
    m2.start_ihd()
    m2.stop_ihd()
    print("diag     : no address or password; kept over a restart")

    # ---- removed
    r = await call("homepower/ihd/tibber/remove")
    assert r[0] == "ok" and r[1]["tibber"] is None and mgr.tibber is None
    await settle()
    assert eid("power", "bridge2_1") is None
    assert "no Tibber Pulse" in (await call("homepower/ihd/tibber/remove"))[2]
    stopped = ihd_tibber.TibberPulse(hass, {"host": "h", "password": PW})
    stopped.stop()
    stopped._tick()
    await mgr.async_close()
    print("E2E TIBBER OK")


async def _err(coro):
    try:
        await coro
    except Exception as err:  # noqa: BLE001
        return err
    return None


asyncio.run(main())
