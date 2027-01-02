"""Run HomePower in real Home Assistant with a simulated battery and write the websocket payloads the panel receives.

Usage: python tests/ha_harness/dump_panel_payload.py tests/panel_dom/payload.json"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import asyncio, json, tempfile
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

OUT = sys.argv[1]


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
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_entries=lambda d: [entry],
                                          async_update_entry=lambda e, options=None, **kw: coord.apply_settings(options) or True)
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    await mgr.save_device({"device_id": "a", "name": "Anker", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": port}, "control_enabled": True})
    await mgr.save_schedule({"id": "Night", "start": "23:30", "end": "07:30", "mode": "charge", "power_w": 2000})
    await mgr.save_goal({"id": "G", "target_soc": 90, "by": "07:00", "days": [0, 1, 2, 3, 4, 5, 6]})
    # sockets (a group of two, one on its own with a long name, one feeding a battery), so every page that draws them is checked
    for ent, v in (("sensor.kettle_power", "1500"), ("sensor.toaster_power", "800"), ("sensor.washing_machine_power", "430"), ("sensor.ebike_power", "200")):
        hass.states.async_set(ent, v, {"unit_of_measurement": "W"})
    for sid, name, ent, group, bat, parent in (("kettle", "Kettle", "sensor.kettle_power", "Kitchen", False, ""), ("toaster", "Toaster", "sensor.toaster_power", "Kitchen", False, ""),
                                               ("washer", "Washing machine in the utility room", "sensor.washing_machine_power", "", False, "a"),   # on the battery's backup sockets
                                               ("ebike", "E-bike", "sensor.ebike_power", "", True, "")):
        await mgr.save_socket({"socket_id": sid, "name": name, "entity": ent, "group": group, "feeds_battery": bat, "parent": parent}, new=True)
    for _ in range(3):
        await coord.async_refresh()
    coord.plan_log.add(dt_util.now(), "a", 1500.0, 1400.0)
    coord._observe_temp(dt_util.now())
    # the Power cuts tab, as if its operator had been read (nothing is asked: the made-up list is put in after the last cycle)
    import time
    from custom_components.homepower.core import powercuts as pc
    coord.settings.dno, coord.settings.dno_postcode, coord.settings.dno_all = "SP", "EH14 2BN", True
    entry_cuts = [pc._cut("INC1", False, "EH14 2BN", "on_site", "Edinburgh", "2026-12-01T08:05+00:00", None, "2026-12-01T14:00+00:00", 40, "A cable fault."),
                  pc._cut("INC2", True, "EH14 2BP", "", "Edinburgh", None, "2026-12-03", "2026-12-03T15:30+00:00", 7, "Planned work.")]
    coord._pc = {"SP": {"asked": time.time(), "received": time.time(), "error": "", "cuts": entry_cuts}}
    # the Weather tab, in the same way (#1358)
    from datetime import timedelta
    from custom_components.homepower.core import meteoalarm as ma
    coord.settings.warn_country, coord.settings.warn_all = "UK", True
    at = lambda h: (dt_util.utcnow() + timedelta(hours=h)).isoformat()      # noqa: E731
    made_up = [{"id": i, "refs": [], "updated": up, "level": level, "type": kind, "event": event, "headline": "Windy weather is likely to bring some disruption",
                "description": "Gusts of 50 to 60 mph.\nStronger on coasts.", "instruction": "Check before you travel.", "impacts": ["Some delays to road and rail"],
                "sender": "UK Met Office", "web": "https://www.metoffice.gov.uk/weather/warnings-and-advice/uk-warnings", "sent": at(-3), "onset": at(begin), "expires": at(begin + 9),
                "where": ["Strathclyde", "Central, Tayside & Fife"], "areas": [], "height": False, "link": ""}
               for i, up, level, kind, event, begin in (("W1", True, 3, 1, "Amber wind warning", -1), ("W2", False, 2, 2, "Yellow snow warning", 12), ("W3", False, 2, 10, "Yellow rain warning", 20))]
    coord._wx = {"UK": {"asked": time.time(), "received": time.time(), "error": "", "unread": 0, "rows": made_up}}
    coord._wx_home, coord._wx_mine = ("UK", ma.Home((55.95, -3.19))), (("UK",), made_up[:2])
    # the Lightning tab, in the same way (#1429)
    from custom_components.homepower.core import lightning as lt, localmap
    from homeassistant.const import STATE_UNKNOWN
    hass.config.latitude, hass.config.longitude = 55.95, -3.19
    coord.settings.lightning = coord.settings.lightning_notify = True
    slot = time.time() // 300 * 300 - 600
    coord._lt_slots = [lt.Slot(slot, lt.Near(21.4, 5), ((55.8, -3.4), (55.74, -3.4)))]
    coord._lt_last, coord._lt_asked = slot, time.time()
    hass.states.async_set("geo_location.lightning_strike_1", STATE_UNKNOWN, {"source": "blitzortung", "latitude": 56.1, "longitude": -3.5, "publication_date": dt_util.utcnow()})
    lightning_map = await coord.lightning_map(True)
    powercuts_map = await coord.powercuts_map()
    # ... and the made-up cuts of the README's picture on the real shapes of their postcodes (#1430)
    shot_cuts = [pc._cut("INCD-100201", False, "EH14 2BN, EH14 1AA"), pc._cut("INCD-100198", False, "G12 8AA, G13 1AA"), pc._cut("INCD-100187", False, "KA1 3AA"), pc._cut("PLAN-20455", True, "DG1 1AA, DG1 2AA")]
    powercuts_shot = coord._pc_place(shot_cuts, "EH14 2BN", "", True, (0.0, 0.0))
    payload = {
        "powercuts_map": powercuts_map,
        "powercuts_shot": {**powercuts_shot, "outline": localmap.outline(powercuts_shot["origin"], powercuts_shot["reach"])},
        "lightning_map": lightning_map,
        "get": H._payload(hass),
        "diag": {"devices": coord.diagnostics(), "events": [list(e) for e in list(coord._snap.events)[-100:]],
                 "alerts": sorted(coord.alerts.active()), "notes": coord.last_result.notes, "decisions": list(reversed(coord.why))[:40]},
        "preview": coord.preview_view(24),
        "tariffs": coord.tariff_comparison(30),
    }
    # The panel tests load the panel files from disk under made-up tags (?v=1): a page with its server's files. The tag that
    # makes an open page reload itself after an update is tested on its own (tests/panel_dom/reload_on_update.mjs).
    payload["get"]["settings"].update(dno="SP", dno_postcode="EH14 2BN", dno_all=True, warn_country="UK", warn_all=True, lightning=True, lightning_notify=True)
    payload["get"]["versions"].pop("asset_tag", None)
    try:
        payload["whatif"] = coord.whatif(30, {"reserve_pct": 20, "cheap_pct": 80}, {"reserve_pct": 10, "cheap_pct": 60})
    except ValueError as err:
        payload["whatif_error"] = str(err)
    open(OUT, "w", encoding="utf8").write(json.dumps(payload, default=str))
    print("wrote", OUT, len(json.dumps(payload, default=str)), "bytes; keys:", sorted(payload["get"].keys()))
    await coord.async_close()


asyncio.run(main())
