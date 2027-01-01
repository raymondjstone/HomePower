"""Every websocket command the panel uses, through HA's real websocket_api decorators, with JSON checks."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, sys, tempfile
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower import websocket_api as H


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
    store = {}
    def update_entry(e, options=None, **kw):
        store["options"] = options; coord.apply_settings(options); return True
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_entries=lambda d: [entry], async_update_entry=update_entry)

    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    cmds = hass.data["websocket_api"]
    print("registered", len(cmds), "commands")

    out = {}
    class Conn:
        user = SimpleNamespace(is_admin=True)
        def __init__(self): self.subscriptions = {}
        def send_result(self, i, result=None): out["r"] = ("ok", json.loads(json.dumps(result)))     # must be JSON serialisable
        def send_error(self, i, code, msg): out["r"] = ("err", code, msg)
        def send_message(self, m): out.setdefault("events", []).append(json.loads(json.dumps(m)))
        def async_handle_exception(self, msg, err): out["r"] = ("exc", repr(err))
    conn = Conn()
    n = [0]

    async def call(type_, **kw):
        n[0] += 1
        msg = {**kw, "id": n[0], "type": type_}          # (the number over anything of that name, as Home Assistant's client does: #1091)
        handler, schema = cmds[type_]
        out.pop("r", None)
        handler(hass, conn, msg if schema is False else schema(msg))
        for _ in range(200):
            if "r" in out: break
            await asyncio.sleep(0.05)
        return out.get("r")

    async def must(type_, **kw):
        r = await call(type_, **kw)
        assert r and r[0] == "ok", (type_, r)
        return r[1]

    conn_cfg = {"host": "127.0.0.1", "port": port}
    probe = await must("homepower/probe", device={"kind": "anker_e5000_pro", "connection": conn_cfg})
    print("probe    :", {k: probe[k] for k in ("soc", "capacity_wh", "max_charge_w", "min_soc", "word_order")})
    assert probe["capacity_wh"] == 10000
    d = await must("homepower/device/save", device={"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "connection": conn_cfg})
    assert d["capacity_wh"] == 10000 and d["control_enabled"] is False
    shown = mgr.public_device({"connection": {"host": "h", "password": "pw", "secret_key": "sk"}})     # what a save answers with (#699)
    assert shown["connection"] == {"host": "h", "password": "", "secret_key": "", "secret_saved": True}, shown
    await must("homepower/device/control", device_id="a", enabled=True)
    await must("homepower/schedule/save", schedule={"id": "S1", "start": "23:30", "end": "07:30", "mode": "charge", "power_w": 2000, "presence": "any", "total_power_w": None})
    await must("homepower/schedule/save", schedule={"id": "S2", "start": "23:30", "end": "07:30", "mode": "discharge", "power_w": 900})
    await must("homepower/goal/save", goal={"id": "G", "target_soc": 90, "by": "07:00", "days": [0, 1, 2, 3, 4, 5, 6], "use_forecast": True})
    # adding (new) a schedule or goal under a name in use is refused; the existing one is kept
    dup = await call("homepower/schedule/save", new=True, schedule={"id": "S1", "start": "01:00", "end": "02:00", "mode": "hold"})
    assert dup[0] == "err" and "already exists" in str(dup) and mgr.schedules["S1"]["mode"] == "charge", dup
    dup = await call("homepower/goal/save", new=True, goal={"id": "G", "target_soc": 50, "by": "06:00"})
    assert dup[0] == "err" and "already exists" in str(dup) and mgr.goals["G"]["target_soc"] == 90, dup
    s = await must("homepower/settings/save", settings={"price_peak": "30", "price_offpeak": "7.5", "offpeak_start": "23:30", "offpeak_end": "05:30",
                                                          "peak_shaving": True, "load_rules": [{"entity": "sensor.ev", "above_w": "1000", "block": "discharge"}]})
    assert s["price_peak"] == 30.0 and coord.settings.engine.peak_shaving
    r = await call("homepower/settings/save", settings={"import_limit_w": "15"})          # kilowatts typed for watts (#1015)
    assert "15 kW enter 15000" in str(r), r
    r = await call("homepower/settings/save", settings={"offpeak_start": "99:99"})
    assert r[0] == "err", r
    await coord._async_update_data()

    payload = await must("homepower/get")
    print("get      :", sorted(payload)[:9], "...")
    assert payload["devices"][0]["connection"].get("secret_key") in (None, ""), "secrets must not reach the browser"
    assert payload["goals"][0]["id"] == "G" and "price_peak" in payload["settings"] and payload["live"]["devices"]["a"]["online"]
    pv = await must("homepower/preview", hours=24)
    print("preview  :", len(pv["segments"]["a"]), "segments,", len(pv["conflicts"]), "conflict(s)")
    assert pv["conflicts"], "S1 and S2 tie at the same priority and clash"
    coord.alerts.observe("offline:a", True, 0.0)        # an active alert: the panel shows it in words, not as "offline:a"
    dg = await must("homepower/diagnostics")
    assert dg["devices"]["a"]["driver"] == "anker_modbus"
    assert "offline:a" in dg["alerts"] and len(dg["alert_labels"]) == len(dg["alerts"]), dg
    lab = dg["alert_labels"][dg["alerts"].index("offline:a")]
    assert "offline:a" not in lab and lab.startswith(mgr.devices["a"]["name"]), lab
    coord.alerts.forget("offline:a")
    await must("homepower/override", device_ids=["a"], mode="charge", power_w=1000, target_soc=100, minutes=10)
    await must("homepower/override/clear", device_ids=["a"])
    await must("homepower/flag", flag="backup", enabled=True); assert mgr.backup
    await must("homepower/flag", flag="away", enabled=True); assert mgr.away
    await must("homepower/flag", flag="backup", enabled=False); await must("homepower/flag", flag="away", enabled=False)
    await must("homepower/pause", paused=True); assert mgr.paused
    await must("homepower/pause", paused=False)
    t = await must("homepower/device/test", device_id="a")
    print("test     :", t["ok"], [x["name"] for x in t["steps"]])
    assert t["ok"]
    # the battery details sheet and changing a setting, through the real websocket machinery
    dev.hold.update({10064: 0, 60000: 100, 60001: 10, 60002: 20, 60003: 1}); dev.inp[32774], dev.inp[32775] = 0b1111011, 0b1111
    det = await must("homepower/device/details", device_id="a")
    assert det["actual"]["soc"] == 62 and any(r["name"] == "SOC" and r["value"] == "62" and r["unit"] == "%" for r in det["registers"]), det["actual"]
    by = {s["key"]: s for s in det["settings"]}
    assert {"work_mode", "charge_limit", "discharge_limit", "backup_reserve"} <= set(by), sorted(by)
    assert by["work_mode"]["locked"] and not by["charge_limit"]["locked"], "HomePower drives the mode, not the limits"
    # opening the sheet and changing a setting must reuse the battery's one connection (these batteries serve a single client), and leave it online
    _opened = []
    _real_open = asyncio.open_connection
    async def _counting_open(*a, **k):
        _opened.append(a); return await _real_open(*a, **k)
    asyncio.open_connection = _counting_open
    try:
        await must("homepower/device/details", device_id="a"); await must("homepower/device/details", device_id="a")
        await must("homepower/device/setting", device_id="a", key="charge_limit", value=95)
        await must("homepower/device/setting", device_id="a", key="charge_limit", value=100)
        await coord._async_update_data()
    finally:
        asyncio.open_connection = _real_open
    assert not _opened, f"the sheet or a change opened {len(_opened)} new connection(s) to the battery"
    assert coord.devices_view()["a"]["online"], "the battery went offline after the sheet was opened"
    r = await call("homepower/device/details", device_id="nope"); assert r[0] == "err", r
    r = await call("homepower/device/setting", device_id="a", key="work_mode", value=1)
    assert r[0] == "err" and "managing" in r[2], r
    r = await must("homepower/device/setting", device_id="a", key="charge_limit", value=90)
    assert dev.hold[60000] == 90 and not r["pending"] and {s["key"]: s for s in r["settings"]}["charge_limit"]["value"] == 90, r
    r = await call("homepower/device/setting", device_id="a", key="charge_limit", value=70)
    assert r[0] == "err" and "between 80 and 100" in r[2] and dev.hold[60000] == 90, r
    r = await call("homepower/device/setting", device_id="nope", key="charge_limit", value=90); assert r[0] == "err", r
    try:
        await call("homepower/device/setting", device_id="a", key="x" * 41, value=1)          # the schema refuses an over-long key before anything runs
        raise AssertionError("an over-long key was accepted")
    except Exception as err:
        import voluptuous as _vol
        assert isinstance(err, _vol.Invalid), err
    # the backup reserve on the battery's card (#788)
    dev.hold.update({60000: 100, 60001: 10, 60002: 20, 60003: 1})
    assert (await must("homepower/reserves"))["reserves"]["a"]["level"] == 20
    assert (await must("homepower/device/reserve", device_id="a", level=35))["reserve"]["level"] == 35 and dev.hold[60002] == 35
    r = await call("homepower/device/reserve", device_id="a", level=5); assert r[0] == "err" and "between 10 and 99" in str(r), r
    r = await call("homepower/device/reserve", device_id="a", on=False); assert r[0] == "err" and "cannot be switched" in str(r), r
    await must("homepower/pause", paused=True)                  # paused: HomePower sends nothing, so the mode is the user's to change
    await must("homepower/device/setting", device_id="a", key="work_mode", value=1)
    assert dev.hold[10064] == 1
    await must("homepower/pause", paused=False)
    # a Solarbank 4 that has gone silent says why, and when it was last read
    from custom_components.homepower.core.models import Actual
    live_actual = coord._snap.devices["a"].actual
    coord._snap.devices["a"].actual = Actual(online=False)
    v = coord.devices_view()["a"]
    assert v["offline_hint"] and "Anker's cloud" in v["why"] and v["last_read_ok"], v
    coord._snap.devices["a"].actual = live_actual
    assert coord.devices_view()["a"]["offline_hint"] is None
    print("details/setting: ok")

    # Never scan the real network from a test: a real battery there accepts only one Modbus client.
    from custom_components.homepower.drivers import discovery as _disc
    _real_scan = _disc.scan
    _disc.scan = lambda hosts, **kw: _real_scan(["127.0.0.1"], port=port)
    r = await call("homepower/discover/anker")
    print("discover :", r[0], r[1])
    assert r[0] == "ok"
    # renamed: it keeps its place in the list, which decides between two of the same priority (#938)
    s1 = mgr.schedules["S1"]
    await must("homepower/schedule/save", new=True, was="S1", schedule={**s1, "id": "S1 new"})
    assert list(mgr.schedules)[:2] == ["S1 new", "S2"] and "S1" not in mgr.schedules, list(mgr.schedules)
    await must("homepower/schedule/save", new=True, was="S1 new", schedule=s1)
    await must("homepower/schedule/save", was="S1", schedule=s1)                      # not renamed, and one whose old name is gone
    await must("homepower/schedule/save", new=True, was="nowhere", schedule={**s1, "id": "S0"})
    assert list(mgr.schedules)[0] == "S1" and list(mgr.schedules)[-1] == "S0", list(mgr.schedules)
    await must("homepower/schedule/delete", schedule_id="S0")
    await must("homepower/goal/save", new=True, was="G", goal={**mgr.goals["G"], "id": "G new"})
    assert "G" not in mgr.goals and "G new" in mgr.goals
    await must("homepower/goal/delete", goal_id="G new"); await must("homepower/schedule/delete", schedule_id="S1")
    await must("homepower/schedule/delete", schedule_id="S2")
    # what came along unseen with a pasted address or name is left out, in whatever is sent (#1123)
    plain, seen = [await must("homepower/probe", device={"kind": "anker_e5000_pro", "connection": {**conn_cfg, "host": h}})
                   for h in ("127.0.0.1", "\u200e127.0.0.1\u202c")]
    assert plain == seen, seen
    bad = await call("homepower/device/save", device={"device_id": "x", "name": "X", "kind": "anker_e5000_pro", "connection": {}})
    assert bad[0] == "err", bad
    # adding (new) a battery whose id is taken is refused: the existing one is not overwritten
    name_before = mgr.devices["a"]["name"]
    dup = await call("homepower/device/save", new=True, device={"device_id": "a", "name": "Other", "kind": "anker_e5000_pro", "connection": conn_cfg})
    assert dup[0] == "err" and "already exists" in str(dup) and mgr.devices["a"]["name"] == name_before, dup
    # live subscription pushes JSON-serialisable events
    handler, schema = cmds["homepower/subscribe"]
    out.pop("r", None); handler(hass, conn, {"id": 999, "type": "homepower/subscribe"} if schema is False else schema({"id": 999, "type": "homepower/subscribe"}))
    await asyncio.sleep(0.3)
    print("subscribe:", out.get("events", [{}])[0].get("event", {}).get("devices", {}).keys())
    assert out["events"] and out["events"][0]["event"]["devices"]["a"]["soc"] == 62
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from custom_components.homepower.const import SIGNAL_UPDATE
    had = len(out["events"]); async_dispatcher_send(hass, SIGNAL_UPDATE); await asyncio.sleep(0.1)
    assert len(out["events"]) > had, "the live feed did not follow the update signal"
    # each update says which configuration is in force, so a page left open fetches it again when it was changed elsewhere (#780)
    async def tag():
        async_dispatcher_send(hass, SIGNAL_UPDATE); await asyncio.sleep(0.1)
        return out["events"][-1]["event"]["config_tag"]
    was = await tag()
    assert was and was == await tag() == (await call("homepower/get"))[1]["config_tag"]
    device = mgr.devices["a"]
    mgr.devices["a"] = {**device, "name": "Changed"}
    assert await tag() != was
    mgr.devices["a"] = device
    assert await tag() == was
    # ...and a sensor given another entity id, which the page asks its history of (#1089)
    ids = mgr.entity_ids
    mgr.entity_ids = lambda: {**ids(), "grid_power": "sensor.renamed"}
    assert await tag() != was
    del mgr.entity_ids
    assert await tag() == was
    # two pages open: one cycle's view is built once and sent to both (#605); a page's first push is its own, and so is the next cycle
    handler(hass, conn, {"id": 998, "type": "homepower/subscribe"} if schema is False else schema({"id": 998, "type": "homepower/subscribe"}))
    await asyncio.sleep(0.1)
    coord = mgr.coordinator; built = []; real_view = coord.view
    coord.view = lambda: built.append(1) or real_view()
    try:
        had = len(out["events"]); async_dispatcher_send(hass, SIGNAL_UPDATE, object()); await asyncio.sleep(0.1)
        assert len(out["events"]) == had + 2 and len(built) == 1, (len(out["events"]) - had, built)
        async_dispatcher_send(hass, SIGNAL_UPDATE, object()); await asyncio.sleep(0.1)
        assert len(built) == 2, built
    finally:
        coord.view = real_view
    # a page that asks for changes: the whole view first, then only the parts that changed, which put together are the view (#873)
    handler(hass, conn, schema({"id": 997, "type": "homepower/subscribe", "changes": True}))
    await asyncio.sleep(0.1)
    whole = out["events"][-1]["event"]
    assert "changed" not in whole and whole["devices"]["a"]["soc"] == 62
    shared, extra = ["one"], {"on": True}
    coord.view = lambda: {**real_view(), "own_list": shared, **({"extra": 1} if extra["on"] else {})}
    try:
        async def step():
            async_dispatcher_send(hass, SIGNAL_UPDATE, object()); await asyncio.sleep(0.1)
            return [e["event"] for e in out["events"] if e["id"] == 997][-1], [e["event"] for e in out["events"] if e["id"] == 999][-1]
        got = []
        for turn in range(4):
            if turn == 2:
                shared.append("two")             # changed in place, the same list as last time: still seen
            extra["on"] = turn != 3
            part, full = await step()
            got.append(part)
            whole = {k: v for k, v in {**whole, **part["changed"]}.items() if k not in part["gone"]}
            assert json.loads(json.dumps(whole)) == json.loads(json.dumps(full)), turn
        assert got[1]["gone"] == [] and "own_list" not in got[1]["changed"] and got[2]["changed"]["own_list"] == ["one", "two"] and got[3]["gone"] == ["extra"], got
        assert len(got[1]["changed"]) < len(whole) / 3, list(got[1]["changed"])
        real_pack = H._packed
        H._packed = lambda view, into: real_pack({"odd": object()}, {})     # no JSON for a part: whole views, then changes again
        try:
            assert (await step())[0]["devices"]["a"]["soc"] == 62
        finally:
            H._packed = real_pack
        kinds = ["changed" in (await step())[0] for _ in range(2)]
        assert kinds == [False, True], kinds
    finally:
        coord.view = real_view
    # testing an already-connected battery reuses the live connection (single-client devices)
    await must("homepower/device/save", device={"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "connection": conn_cfg})
    live = mgr._adapters["a"][1].driver.client
    opened = []
    orig = asyncio.open_connection
    async def counting(*a, **k): opened.append(a); return await orig(*a, **k)
    asyncio.open_connection = counting
    try:
        again = await must("homepower/probe", device={"device_id": "a", "kind": "anker_e5000_pro", "connection": conn_cfg})
        n_live = len(opened)
        await must("homepower/probe", device={"kind": "anker_e5000_pro", "connection": conn_cfg})   # a new one there: over the same connection (#1006)
    finally:
        asyncio.open_connection = orig
    print("probe reuse: new connections opened for the live battery =", n_live, "(new battery:", len(opened) - n_live, ")")
    assert again["soc"] == 62 and n_live <= 1 and len(opened) - n_live == 0
    # scenes, backup and restore through the websocket (results must be JSON-safe)
    g = await must("homepower/get")
    assert any(x["name"] == "Holiday" for x in g["scenes"]) and "combined" in g["live"] and "health" in g["live"]
    await must("homepower/scene/save", scene={"name": "WS scene", "away": True, "settings": {"import_limit_w": 5000}})
    await must("homepower/scene/apply", name="WS scene")
    assert mgr.away and coord.settings.engine.import_limit_w == 5000
    r = await call("homepower/scene/apply", name="missing"); assert r[0] == "err", r
    r = await call("homepower/scene/save", scene={"name": ""}); assert r[0] == "err", r
    r = await call("homepower/scene/save", new=True, scene={"name": "WS scene", "backup": True})
    assert r[0] == "err" and "already exists" in str(r) and mgr.scenes["WS scene"].get("away") is True, r
    await must("homepower/scene/apply", name="Normal"); assert not mgr.away
    dump = await must("homepower/export")
    assert dump["homepower_export"] == 1 and dump["devices"] and not dump["includes_secrets"]
    await must("homepower/scene/save", new=True, was="WS scene", scene={"name": "WS scene 2", "away": True})
    assert "WS scene" not in mgr.scenes and "WS scene 2" in mgr.scenes
    await must("homepower/scene/delete", name="WS scene 2")
    res = await must("homepower/import", data=dump)
    assert "WS scene" in mgr.scenes and res["skipped"] == [], res
    r = await call("homepower/import", data={"nope": 1}); assert r[0] == "err", r
    # a setup copy for another Home Assistant (#420): no addresses or keys; restored here, its schedules keep this battery
    setup = await must("homepower/export_setup")
    assert setup["kind"] == "homepower_setup" and setup["batteries"] and "connection" not in json.dumps(setup) and "127.0.0.1" not in json.dumps(setup)
    setup["batteries"] = [{**b, "device_id": "elsewhere"} for b in setup["batteries"]]           # (that house's own ids)
    setup["schedules"] = [{"id": "Copied", "start": "01:00", "end": "02:00", "mode": "hold", "device_ids": ["elsewhere"]},
                          {"id": "lost", "start": "01:00", "end": "02:00", "mode": "hold", "device_ids": ["gone"]}]
    setup["settings"] = {**setup["settings"], "grid_import_entity": "sensor.elsewhere", "notify_service": "notify.elsewhere",
                         "appliance_energy_entities": "sensor.elsewhere_washer", "load_rules": [{"entity": "sensor.elsewhere_ev", "block": "both"}]}
    grid_before = entry.options.get("grid_import_entity")
    res = await must("homepower/import", data=setup)
    assert res["added"]["devices"] == 0 and res["added"]["schedules"] == 1 and any("lost" in n for n in res["skipped"]), res
    assert any("sensor.elsewhere" in n for n in res["skipped"]) and any("notify.elsewhere" in n for n in res["skipped"]), res
    assert any("sensor.elsewhere_washer" in n for n in res["skipped"]) and any("sensor.elsewhere_ev" in n for n in res["skipped"]), res   # (#441)
    assert "elsewhere" not in str(store["options"].get("appliance_energy_entities")) and "elsewhere" not in str(store["options"].get("load_rules")), store["options"]
    assert store["options"].get("grid_import_entity") == grid_before and store["options"].get("notify_service") != "notify.elsewhere"   # that house's: not used here
    assert mgr.schedules["Copied"]["device_ids"] == ["a"] and "lost" not in mgr.schedules, mgr.schedules
    await must("homepower/schedule/delete", schedule_id="Copied")
    # ---- the register watch, labels, what-if, readiness, decisions and the saved copies
    rr = await must("homepower/device/registers", device_id="a", addresses=[10014, 10015, 10064], names=True)
    assert rr["values"]["10014"] == 62 and "names" in rr, rr
    n1 = await must("homepower/device/register_notes", device_id="a", address=10080, label="Grid fail sensitivity")
    assert n1["notes"] == {"10080": "Grid fail sensitivity"} and (await must("homepower/device/register_notes", device_id="a"))["notes"] == n1["notes"]
    assert (await must("homepower/device/register_notes", device_id="a", address=10080, label=""))["notes"] == {}
    try:
        await call("homepower/device/registers", device_id="a", addresses=[]); raise SystemExit("an empty register list must be refused")
    except Exception as e:  # noqa: BLE001 - the schema refuses it before the handler runs
        assert "length of value" in str(e), e
    r = await call("homepower/whatif", base={"reserve": 10, "cheap": 0}, alt={"reserve": 10, "cheap": 80}); assert r[0] == "err" and "tariff" in r[2].lower(), r
    await coord.async_refresh()
    v = (await must("homepower/get"))["live"]
    assert v["readiness"] is None or "usable_kwh" in v["readiness"]
    assert "grid_events" in v and "trend" in v and "forecast_reserve" in v
    dg = await must("homepower/diagnostics")
    assert dg["decisions"] and dg["decisions"][0]["name"] and "inputs" in dg["decisions"][0], dg.get("decisions")
    b = await must("homepower/backups/now"); assert b["backups"], b
    name = b["backups"][0]["name"]
    folder = mgr._backup_dir
    mgr._backup_dir = lambda: os.path.join(folder(), name)                  # a disk that refuses: said in words (#1030)
    r = await call("homepower/backups/now"); assert r[0] == "err" and "the copy could not be written" in str(r), r
    mgr._backup_dir = folder
    res = await must("homepower/backups/restore", name=name); assert res["skipped"] == [], res
    r = await call("homepower/backups/restore", name="../../etc/passwd"); assert r[0] == "err", r
    # a price over 1000 a kWh: a slip in pounds, a price in dong (#1310): saved, looked at and restored
    dong, was = {"compare_tariffs": "EVN; peak=3151"}, entry.options
    r = await call("homepower/settings/save", settings=dong); assert r[0] == "err" and "within" in str(r), r
    object.__setattr__(entry, "options", {**was, "currency": "₫"})          # (as Home Assistant keeps it once saved)
    await must("homepower/settings/save", settings=dong)
    assert coord.tariff_comparison(7)["tariffs"][0]["name"] == "EVN"
    for more, skips in (({}, 0), ({"currency": "£"}, 1), ({"currency": "VND"}, 0)):
        res = await must("homepower/import", data={**dump, "settings": {**dong, **more}})
        assert len([x for x in res["skipped"] if "within" in x]) == skips, (more, res["skipped"])
    object.__setattr__(entry, "options", was)
    coord.apply_settings({"compare_tariffs": "Go; peak=0.30; cheap=0.10; window=00:30-05:30; export=0.05"})
    for i in range(1, 6):
        coord.usage.days[f"2026-11-0{i}"] = {"imp": [0.1] * 48, "exp": [0.0] * 48, "load": [0.4] * 48, "pv": [0.0] * 48}
    wi = await must("homepower/whatif", days=30, base={"reserve": 10, "cheap": 0}, alt={"reserve": 10, "cheap": 100})
    assert wi["days"] == 5 and wi["alt"]["cost"] < wi["base"]["cost"] and wi["tariff"] == "Go", wi
    # more battery (#363): the same settings with 10 kWh added cost no more
    big = await must("homepower/whatif", days=30, base={"reserve": 10, "cheap": 100}, alt={"reserve": 10, "cheap": 100, "add_kwh": 10, "solar_pct": 150})
    assert big["alt"]["cost"] <= big["base"]["cost"] and big["base"]["cost"] == wi["alt"]["cost"], big
    json.dumps(wi)
    real_overall, coord.health.overall = coord.health.overall, lambda *_a: 64.0            # its measured losses (#877), 95 % until then
    lossy = await must("homepower/whatif", days=30, base={"reserve": 10, "cheap": 100}, alt={"reserve": 10, "cheap": 0})
    coord.health.overall = real_overall
    assert wi["one_way_pct"] == 95 and lossy["one_way_pct"] == 80, (wi, lossy)
    coord.grid_events.observe("a", "A", True, dt_util.now(), 80); coord.grid_events.observe("a", "A", False, dt_util.now(), 70)
    dig = coord._weekly_digest(dt_util.now())
    assert "Last 7 days" in dig and "1 grid outage" in dig, dig
    rd = coord.readiness()
    assert rd is None or (rd["usable_kwh"] > 0 and rd["basis"]), rd
    # the assumption is said while a battery counted is not marked as powering the house in a power cut (#609)
    if rd is not None:
        assert rd["assumes_house"] is True, rd
        marked = [a for a in coord.adapters if not a.config.extra.get("backup_powers_house")]
        for a in marked:
            a.config.extra["backup_powers_house"] = True
        assert coord.readiness()["assumes_house"] is False
        for a in marked:
            a.config.extra.pop("backup_powers_house")
    # with no usual use learnt yet: the house's use now (the same figure as the Flow's House), never one battery's own load
    real_exp, real_hl = coord.profile.expected_wh, coord._house_load
    coord.profile.expected_wh = lambda *_a, **_k: None
    coord._house_load = lambda *_a, **_k: 1000.0
    rd = coord.readiness()
    assert rd is not None and rd["basis"] == "the load right now" and abs(rd["hours"] - min(rd["usable_kwh"], 72.0)) <= 0.1, rd
    # the same usable energy as Overview's total beside it (rounded the same way; a reading over 100 % counted as 100 %)
    real_sa = coord.shown_actual
    from dataclasses import replace as _rep
    from custom_components.homepower.core.models import Actual
    def usable(soc):
        return sum(max(0.0, min(100.0, soc) - a.config.caps.min_soc) / 100 * a.config.caps.capacity_wh for a in coord.adapters) / 1000
    edge = next(x / 1000 for x in range(30000, 90000) if round(usable(x / 1000), 1) != round(round(usable(x / 1000), 2), 1))   # (rounding once and twice differ)
    # its own 35 % reserve is kept from everyday use, and is there for a power cut (#790)
    coord.shown_actual = lambda did: _rep(real_sa(did) or Actual(online=True), online=True, soc=100.0)
    comb, whole = coord._combined({"a": coord.shown_actual("a")}), coord.readiness()["usable_kwh"]
    assert mgr.kept_back("a") == 35 and comb["usable_kwh"] == 6.5 and whole == 9.0, (comb, whole)
    assert coord.readiness()["reserve_kwh"] == 2.5          # and the page says that is the difference (#1128)
    mgr._adapters["a"][1].driver._limits = None
    for soc in (101.0, 47.3, edge):
        coord.shown_actual = lambda did, s=soc: _rep(real_sa(did) or Actual(online=True), online=True, soc=s)
        acts = {a.config.device_id: coord.shown_actual(a.config.device_id) for a in coord.adapters}
        comb = coord._combined(acts)
        assert f"{coord.readiness()['usable_kwh']:.1f}" == f"{comb['usable_kwh']:.1f}", (soc, coord.readiness(), comb)
        assert coord.readiness()["reserve_kwh"] == 0
    coord.shown_actual = real_sa
    coord.profile.expected_wh, coord._house_load = real_exp, real_hl
    print("new      : registers, labels, what-if, readiness, decisions, backups OK |", dig[:60])
    # suppress and snooze one alert for one battery, and bring it back; a snooze of a silly length is refused by the schema
    await must("homepower/alert/suppress", key="offline:a", suppressed=True, hours=24)
    assert mgr.suppressed["offline:a"]["until"], mgr.suppressed
    await must("homepower/alert/suppress", key="offline:a", suppressed=False)
    await must("homepower/alert/suppress", key="offline:a", suppressed=False)         # not suppressed: nothing to do, no error
    assert "offline:a" not in mgr.suppressed
    try:
        r = await call("homepower/alert/suppress", key="offline:a", hours=-5)
        assert r is None or r[0] == "err", r
    except Exception:  # noqa: BLE001 - the schema refuses it before the handler runs
        pass
    r = await call("homepower/alert/suppress", key="nonsense"); assert r[0] == "err" and "unknown alert" in str(r), r
    # a setup-check item dismissed from Overview, and shown again (#243)
    await must("homepower/setup/dismiss", key="solar_forecast")
    assert "solar_forecast" in mgr.setup_dismissed
    await must("homepower/setup/dismiss", key="solar_forecast", dismissed=False)
    assert "solar_forecast" not in mgr.setup_dismissed
    r = await call("homepower/setup/dismiss", key="  "); assert r[0] == "err" and "unknown setup item" in str(r), r
    # the hardware-report prompt answered
    await must("homepower/hardware_report/answer", kinds=["anker_e5000_pro"], never=False)
    assert mgr.hw_asked == {"anker_e5000_pro"} and not mgr.hw_never
    await must("homepower/hardware_report/answer", kinds=[], never=True)
    assert mgr.hw_never
    print("alerts   : suppress / snooze / unsuppress and the hardware-report answer, over the websocket")
    await must("homepower/device/delete", device_id="a")
    assert not mgr.devices
    # guided first control: started from monitor-only, a second start and a second stop refused
    await must("homepower/device/save", device={"device_id": "t", "name": "T", "kind": "anker_e5000_pro", "connection": conn_cfg})
    await coord.async_refresh()
    tv = await must("homepower/trial/start", device_id="t", days=1)
    assert tv["stage"] == "hold" and mgr.devices["t"]["control_enabled"], tv
    assert (await call("homepower/trial/start", device_id="t"))[0] == "err"
    await must("homepower/trial/stop", device_id="t", keep=False)
    assert (await call("homepower/trial/stop", device_id="t"))[0] == "err" and not mgr.devices["t"]["control_enabled"]
    print("trial    : started and stopped over the websocket; a second start or stop is refused")
    hass.states.async_set("switch.washer", "off")
    run = await must("homepower/appliance/plan", entity_id="switch.washer", minutes=60, by="07:00")
    assert run["state"] == "waiting" and run["entity_id"] == "switch.washer", run
    assert (await call("homepower/appliance/plan", entity_id="light.x", minutes=60, by="07:00"))[0] == "err"
    await must("homepower/appliance/cancel", run_id=run["id"])
    assert (await call("homepower/appliance/cancel", run_id=run["id"]))[0] == "err"
    print("appliance: planned and cancelled over the websocket; a non-switch and a second cancel are refused")

    await coord.async_close(); srv.close(); await srv.wait_closed()
    print("E2E5 OK")

asyncio.run(main())
