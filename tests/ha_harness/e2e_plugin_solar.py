"""Plug-in solar (#496-#498) against real Home Assistant: an APsystems EZ1 and an OpenDTU (both simulated over HTTP) added as
meters, their solar counted as other solar, the OpenDTU's password never sent to the panel or in a backup, and with
'Limit plug-in solar output' on: the EZ1 turned down while exporting costs money, put back afterwards, kept over a
restart, put back when HomePower stops and when its meter is removed."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile, time
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from aiohttp import web
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator


def ez1_app(state):
    async def handle(req):
        p = req.path
        state["asked"].append(p)
        if p == "/getOutputData":
            return web.json_response({"data": {"p1": state["p1"], "p2": state["p2"], "e1": 0.4, "e2": 0.4, "te1": 5, "te2": 5}, "message": "SUCCESS"})
        if p == "/getDeviceInfo":
            return web.json_response({"data": {"deviceId": "E17000123", "devVer": "EZ1 1.7", "minPower": "30", "maxPower": "800"}, "message": "SUCCESS"})
        if p == "/getMaxPower":
            return web.json_response({"data": {"maxPower": str(state["limit"])}, "message": "SUCCESS"})
        if p == "/setMaxPower" and state.get("refuse"):
            return web.Response(status=500)
        if p == "/setMaxPower":
            state["limit"] = int(req.query["p"])
            state["p1"] = state["p2"] = min(state["p1"], state["limit"] / 2)
            return web.json_response({"data": {"maxPower": str(state["limit"])}, "message": "SUCCESS"})
        return web.Response(status=404)
    app = web.Application()
    app.router.add_get("/{tail:.*}", handle)
    return app


def dtu_app(state):
    async def live(req):
        return web.json_response({"inverters": [{"serial": "116180000001", "name": "Shed", "reachable": True, "AC": {"0": {"Power": {"v": 250}}}}],
                                  "total": {"Power": {"v": 250}, "YieldDay": {"v": 900}, "YieldTotal": {"v": 12.5}}})

    async def status(req):
        return web.json_response({"116180000001": {"limit_relative": state["pct"], "max_power": 600}})

    async def config(req):
        if req.headers.get("Authorization") is None:
            return web.Response(status=401)
        body = json.loads((await req.post())["data"])
        state["pct"] = body["limit_value"]
        return web.json_response({"type": "success", "message": "Settings saved!"})
    app = web.Application()
    app.router.add_get("/api/livedata/status", live)
    app.router.add_get("/api/limit/status", status)
    app.router.add_post("/api/limit/config", config)
    return app


async def serve(app):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, site._server.sockets[0].getsockname()[1]


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    ez = {"p1": 300.0, "p2": 300.0, "limit": 800, "asked": []}
    dtu = {"pct": 100.0}
    (ez_run, ez_port), (dtu_run, dtu_port) = await serve(ez1_app(ez)), await serve(dtu_app(dtu))
    import aiohttp
    from homeassistant.helpers import aiohttp_client
    session = aiohttp.ClientSession()                # (Home Assistant's own needs its network set up: a plain one here)
    aiohttp_client.async_get_clientsession = lambda hass: session
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    now = dt_util.now()
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    opts = {}

    async def check():
        """One curtail check now, whatever the clock the coordinator's own refresh last ran it at."""
        coord._curtail_at = -1e18
        await coord._curtail_solar(now, 0.0, None)

    def save(**kw):
        opts.update(kw)
        coord.apply_settings(dict(opts))

    await mgr.save_meter({"meter_id": "balcony", "name": "Balcony", "kind": "apsystems_ez1", "connection": {"host": "127.0.0.1", "port": ez_port}}, new=True)
    await mgr.save_meter({"meter_id": "shed", "name": "Shed", "kind": "opendtu",
                          "connection": {"host": "127.0.0.1", "port": dtu_port, "password": "s3cret"}}, new=True)
    await coord.async_refresh()
    v = coord.view()
    assert v["meters"]["balcony"]["solar_w"] == 600 and v["meters"]["shed"]["solar_w"] == 250, v["meters"]
    assert coord.solar_ext_w == 850, coord.solar_ext_w
    t = await mgr.probe_meter({**mgr.meters["balcony"]})
    assert t["online"] and t["solar_w"] == 600, t                                  # the form's Test: a real answer
    print("read     : EZ1 600 W and OpenDTU 250 W, counted as other solar")

    # ---- the password stays on the server
    pub = {m["meter_id"]: m for m in mgr.public_meters()}
    assert pub["shed"]["connection"]["password"] == "" and pub["shed"]["connection"]["secret_saved"], pub
    assert mgr.export_all({})["meters"][1]["connection"]["password"] == ""
    assert mgr.export_all({}, include_secrets=True)["meters"][1]["connection"]["password"] == "s3cret"
    await mgr.save_meter({**pub["shed"], "name": "Shed PV"})                 # saved from the panel with the box left empty: kept
    assert mgr.meters["shed"]["connection"]["password"] == "s3cret" and mgr.meters["shed"]["name"] == "Shed PV"
    await mgr.save_meter({**pub["shed"], "connection": {**pub["shed"]["connection"], "host": "127.0.0.2"}})   # another address: not sent there
    assert "password" not in mgr.meters["shed"]["connection"], mgr.meters["shed"]
    await mgr.save_meter({**pub["shed"], "connection": {"host": "127.0.0.1", "port": dtu_port, "password": "s3cret"}})
    copy = mgr.export_all({})                                                # a restored copy has no password in it: the stored one stays (#714)
    assert (await mgr.import_all(copy, entry))["added"]["meters"] == 2 and mgr.meters["shed"]["connection"]["password"] == "s3cret", mgr.meters
    print("secret   : the OpenDTU password never sent to the panel or a backup, kept when left empty")

    # ---- off by default: nothing changed
    coord._export_price_now = lambda rates, n: -0.05
    coord._live_grid = lambda: -500.0
    await coord._curtail_solar(now, 1000.0, object())
    assert ez["limit"] == 800 and not coord.curtail_held and coord.view()["curtail"] == {}
    print("off      : nothing touched")

    # ---- on: turned down after two checks, while exporting costs money
    save(solar_curtail=True)
    coord._curtail_at = -1e18
    await coord._curtail_solar(now, 2000.0, None)                                    # (no import prices set: the export price counts all the same, #713)
    assert ez["limit"] == 800, "one check of export is not enough"
    await coord._curtail_solar(now, 2010.0, None)
    assert ez["limit"] == 800, "at most every half minute"
    await coord._curtail_solar(now, 2030.0, None)
    held = dict(coord.curtail_held)
    assert set(held) == {"balcony"} and ez["limit"] == 100, (held, ez)              # the biggest first: 600 - 500 W
    assert coord.view()["curtail"]["balcony"]["limit_w"] == 100 and coord.view()["curtail"]["balcony"]["why"] == "price"
    # a battery on its own control hides the house's use from the grid reading: what it gives counts (#1055)
    from types import SimpleNamespace as NS
    from custom_components.homepower.core.models import Actual, Desired, Mode
    bat = NS(actual=Actual(online=True, soc=60, power_w=-1200.0), desired=None, decision=None, awaiting_confirm=False)
    assert coord._curtail_batteries() == 0.0
    coord._snap.devices["b"] = bat
    assert coord._curtail_batteries() == 1200.0
    from custom_components.homepower.core.reconcile import Decision
    bat.desired = Desired(Mode.HOLD)
    assert coord._curtail_batteries() == 1200.0, "monitor-only: planned to hold, but sent nothing (#1242)"
    bat.decision, bat.awaiting_confirm = Decision.APPLY, True
    assert coord._curtail_batteries() == 1200.0, "its first command is still to be allowed"
    bat.awaiting_confirm = False
    bat.desired = Desired(Mode.DISCHARGE, 1200)
    assert coord._curtail_batteries() == 0.0, "told to: that is not the house's use"
    bat.desired, bat.actual = Desired(Mode.AUTO), Actual(online=True, soc=60, power_w=400.0)
    assert coord._curtail_batteries() == 0.0, "charging"
    del coord._snap.devices["b"]
    # a slow meter: the reading from before the cut does not cut again; the next one, with what a battery has taken since, is used (#739)
    coord.grid_age_s = 20.0
    assert coord._curtail_grid() is None
    coord._curtail_set -= 60
    coord.grid_shift = 200.0
    assert coord._curtail_grid() == -300.0
    coord._grid_window = (1.0, 90.0)                                                # (an average that began before the cut)
    assert coord._curtail_grid() is None
    coord.grid_age_s, coord.grid_shift, coord._grid_window = None, 0.0, None
    print("cut      : the EZ1 turned down to 100 W while exporting costs money")

    # ---- a restore that changes that meter puts its limit back first (#714)
    copy = mgr.export_all({})
    coord._curtail_at = 1e18                                                  # (the refresh after a restore does not turn it down again)
    await mgr.import_all({**copy, "meters": [{**m, "name": m["name"] + " x"} for m in copy["meters"]]}, entry)
    assert ez["limit"] == 800 and not coord.curtail_held, (ez, coord.curtail_held)
    ez.update(p1=300.0, p2=300.0)
    await mgr.import_all(copy, entry)
    coord._curtail_over = 0
    await check(); await check()
    assert dict(coord.curtail_held) == held and ez["limit"] == 100, (coord.curtail_held, ez)

    # ---- kept over a restart
    await mgr._save()
    mgr2 = HomePowerManager(hass); await mgr2.async_load()
    c2 = HomePowerCoordinator(hass, entry, mgr2, *mgr2.build())
    assert c2.curtail_held == held, c2.curtail_held
    c2.stop_listening()
    print("restart  : what HomePower lowered is remembered")

    # ---- importing again: put back to the user's own limit
    coord._live_grid = lambda: 900.0
    await coord.async_refresh()
    await check()
    assert ez["limit"] == 800 and not coord.curtail_held, (ez, coord.curtail_held)
    print("back     : put back to 800 W once importing")

    # ---- the user changes the limit themselves: theirs
    coord._live_grid = lambda: -600.0
    ez["p1"] = ez["p2"] = 300.0
    await coord.async_refresh()
    for _ in range(2):
        await check()
    assert ez["limit"] < 800 and coord.curtail_held
    ez["limit"] = 700
    coord._export_price_now = lambda rates, n: 0.15
    await check()
    assert ez["limit"] == 700 and not coord.curtail_held, "a limit changed by hand is left alone"
    print("theirs   : a limit changed by hand is left alone")

    # ---- editing a meter while its limit is lowered: put back first, through the meter as it was
    coord._export_price_now = lambda rates, n: -0.05
    ez["limit"] = 800
    await coord.async_refresh()
    for _ in range(2):
        await check()
    assert coord.curtail_held and ez["limit"] < 800
    coord._curtail_at = 1e18                                                  # (nor does the refresh after an edit)
    await mgr.save_meter({**mgr.meters["balcony"], "name": "Balcony PV"})
    assert ez["limit"] == 800 and "balcony" not in coord.curtail_held, (ez, coord.curtail_held)     # (the shed's, not edited, stays)
    await mgr.save_meter({**mgr.meters["balcony"], "name": "Balcony"})
    coord.set_meters(mgr.build_meters())
    print("edit     : put back before an edit")

    # ---- paused: everything put back
    coord._export_price_now = lambda rates, n: -0.05
    ez["limit"] = 800
    ez["p1"] = ez["p2"] = 300.0
    await coord.async_refresh()
    for _ in range(2):
        await check()
    assert coord.curtail_held
    mgr.paused = True
    await check()
    assert ez["limit"] == 800 and not coord.curtail_held
    mgr.paused = False
    print("paused   : put back")

    # ---- asleep for the night (no answer with the sun down): its limit left alone, not read every half minute
    for mid in ("balcony", "shed"):
        coord.meter_readings[mid].info["asleep"] = True
    asked = len(ez["asked"])
    for _ in range(2):
        await check()
    assert not coord.curtail_held and not any("MaxPower" in a for a in ez["asked"][asked:]), ez["asked"][asked:]
    await coord.async_refresh()
    print("asleep   : left alone at night")

    # ---- the EZ1 unreachable: no crash, held kept to put back later
    for _ in range(2):
        await check()
    assert coord.curtail_held
    await ez_run.cleanup()
    await check()
    assert coord.curtail_held, "kept to put back when it answers again"
    ez_run, _ = None, None
    runner = web.AppRunner(ez1_app(ez)); await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", ez_port).start()
    ez_run = runner
    print("offline  : kept to put back")

    # ---- the EZ1 refusing a limit: put back later (one HomePower held), or nothing held (a first cut)
    ez["refuse"] = True
    coord._live_grid = lambda: 900.0
    await check()
    assert coord.curtail_held.get("balcony"), "a limit that could not be put back stays held"
    await coord.release_curtail("balcony")                 # stopping: logged, kept to put back next time
    assert coord.curtail_held.get("balcony")
    ez["refuse"] = False
    await coord.release_curtail("balcony")
    assert "balcony" not in coord.curtail_held and ez["limit"] == 800
    coord._live_grid = lambda: -600.0
    await coord.async_refresh()
    ez["refuse"] = True
    for _ in range(2):
        await check()
    assert "balcony" not in coord.curtail_held, "a first cut that was refused holds nothing"
    ez["refuse"] = False
    for _ in range(2):
        await check()
    assert coord.curtail_held.get("balcony")
    print("refused  : a refused limit is tried again, never lost")

    # ---- the meter removed while its limit is on its way: noted first, then put back (#1060)
    await coord.release_curtail("balcony")
    assert ez["limit"] == 800 and "balcony" not in coord.curtail_held
    coord._curtail_set, coord._curtail_over = -1e18, 1     # (one check of export already: the next one cuts)
    src = next(x for m, x in coord.meters if m["meter_id"] == "balcony")
    real_set = src.limit_set
    async def slow_set(w):
        await asyncio.sleep(0.3)
        await real_set(w)
    src.limit_set = slow_set
    asked = len(ez["asked"])
    cutting = asyncio.ensure_future(check())
    await asyncio.sleep(0.15)
    assert not cutting.done() and not any("setMaxPower" in a for a in ez["asked"][asked:])           # (on its way)
    await coord.release_curtail("balcony")
    await cutting
    assert any("setMaxPower" in a for a in ez["asked"][asked:]), ez["asked"][asked:]
    del src.limit_set
    assert ez["limit"] == 800 and "balcony" not in coord.curtail_held, (ez, coord.curtail_held)
    coord._curtail_set = -1e18
    for _ in range(2):
        await check()
    assert coord.curtail_held.get("balcony")

    # ---- paused right after a cut the inverter does not show yet (its radio is slow): put back at once, not waited for (#835)
    cut = ez["limit"]
    ez["limit"] = 800
    coord._curtail_sent["balcony"] = (800.0, time.time(), None)
    assert cut < 800 and coord.curtail_held.get("balcony")
    asked, mgr.paused = len(ez["asked"]), True
    await check()
    mgr.paused = False
    assert "/setMaxPower" in ez["asked"][asked:] and ez["limit"] == 800, ez
    assert "balcony" not in coord.curtail_held and "balcony" not in coord._curtail_sent, (coord.curtail_held, coord._curtail_sent)
    for _ in range(2):
        await check()
    print("not shown: put back without waiting for the limit to show")

    # ---- a held limit whose meter has gone (or can no longer be limited): dropped
    from custom_components.homepower.core.curtail import Held
    coord.curtail_held["ghost"] = Held(None, 100)
    await check()
    assert "ghost" not in coord.curtail_held
    coord.curtail_held["ghost"] = Held(None, 100)
    await coord.release_curtail()
    assert "ghost" not in coord.curtail_held and ez["limit"] == 800
    meters_were, coord.meters = coord.meters, []
    await check()                                         # nothing to limit and nothing held: nothing done
    assert not coord.curtail_held
    coord.meters = meters_were
    print("gone     : a limit with no meter is dropped")

    # ---- stopping HomePower puts it back
    await coord.release_curtail()
    assert ez["limit"] == 800 and not coord.curtail_held, ez
    for _ in range(2):
        await check()
    assert coord.curtail_held
    await mgr.delete_meter("balcony")                     # removed: put back first
    assert ez["limit"] == 800, ez
    coord.set_meters(mgr.build_meters())
    await check()
    assert "balcony" not in coord.curtail_held, coord.curtail_held
    print("stop     : put back when stopping or when its meter is removed")

    await coord.async_close()
    await mgr.async_close()
    await ez_run.cleanup()
    await dtu_run.cleanup()
    await session.close()
    print("OK: plug-in solar (EZ1, OpenDTU): read, secret kept, output limited while exporting does harm, and put back")


asyncio.run(main())
