"""Every websocket command, through HA's real websocket_api decorators, given junk its schema lets through (numbers where lists
belong, lists where text belongs...): each must answer or refuse in words, never fail with Python's own error (#645)."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "tests", "ha_harness")]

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
        msg = {"id": n[0], "type": type_, **kw}
        handler, schema = cmds[type_]
        out.pop("r", None)
        handler(hass, conn, msg if schema is False else schema(msg))
        for _ in range(200):
            if "r" in out: break
            await asyncio.sleep(0.05)
        return out.get("r")


    import voluptuous as vol, random
    from custom_components.homepower.core.setup_copy import KIND
    SKIP = ("discover", "scan_ports", "update/install", "pushover", "probe", "hardware_report", "shelly", "pair", "takeover",
            "action", "registers", "device/test", "device/scan", "meter/found", "solar_forecast", "anker/save", "anker/refresh",
            "ecoflow_app/save", "ecoflow_app/refresh", "ihd/", "subscribe", "backups/restore", "safe")
    await mgr.save_device({"device_id": "a", "name": "A", "kind": "anker_x1", "capacity_wh": 10000, "max_charge_w": 3000,
                           "max_discharge_w": 3000, "min_soc": 10, "connection": {"host": "127.0.0.1", "port": port}})
    KEYS = ["device_id", "name", "kind", "key", "id", "start", "end", "days", "device_ids", "slots", "week", "settings", "mode",
            "power_w", "soc", "target_soc", "connection", "capacity_wh", "order", "index", "enabled", "date", "when", "entity",
            "entity_id", "rows", "minutes", "until", "batteries", "items", "price", "tariff", "flag", "value", "setting", "notes",
            "meter_id", "socket_id", "was", "deadline", "kwh", "hours", "appliance", "goal", "scene", "on", "limit_w", "reason"]
    JUNK = [5, [], {}, "x", None, [1, "a"], {"a": {}}, -1, True, "25:99", [{}], [[1]], 1e308]
    bad = {}; TALLY = {}
    rnd = random.Random(1)
    for t, (h, schema) in sorted(cmds.items()):
        if not t.startswith("homepower/") or any(s in t for s in SKIP):
            continue
        fields = {}
        if schema is not False:
            for k, v in schema.schema.items() if hasattr(schema, "schema") else []:
                name = str(k)
                if name in ("type", "id"):
                    continue
                fields[name] = v
        for trial in range(120):
            kw = {}
            for f, typ in fields.items():
                if typ is dict:
                    kw[f] = {k: rnd.choice(JUNK) for k in rnd.sample(KEYS, rnd.randint(0, 8))}
                    if t == "homepower/import":          # a restore file or setup copy, damaged (#644)
                        kw[f].update({"homepower_export": 1, "kind": rnd.choice([KIND, None])})
                elif typ is list:
                    kw[f] = [rnd.choice(JUNK + [{k: rnd.choice(JUNK) for k in rnd.sample(KEYS, 4)}]) for _ in range(rnd.randint(0, 3))]
                else:
                    kw[f] = rnd.choice(JUNK + ["a", 0, 1])
            try:
                r = await asyncio.wait_for(call(t, **kw), 15)
            except vol.Invalid:
                continue
            except Exception as e:
                r = ("raise", repr(e)[:200])
            TALLY[(r or ("none",))[0]] = TALLY.get((r or ("none",))[0], 0) + 1
            if r and r[0] in ("exc", "raise"):
                bad.setdefault(t, (kw, r))
    for t, (kw, r) in bad.items():
        print("BAD", t, json.dumps(kw, default=str)[:300], r)
    assert not bad, sorted(bad)
    assert TALLY.get("ok", 0) > 500 and TALLY.get("err", 0) > 100, TALLY        # junk that got past the schemas, both ways
    print("E2E WS FUZZ OK", TALLY)

asyncio.run(main())
