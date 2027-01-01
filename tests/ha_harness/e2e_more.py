"""More optional extras (#410-#420) against real Home Assistant: each off by default and showing nothing, then switched on:
the bill check and its message, live Octopus prices in the comparison lines, the evening preview, heating and hot water as
storage (and put back when HomePower stops), the good-time sensors, dirty panels, a charge reading that jumps, alarm help,
who gets which messages, the year in review, and all of it kept over a restart."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile
from datetime import datetime, time, timedelta
from types import MappingProxyType, SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.core.models import Actual
from custom_components.homepower.core.rates import RateTable, Slot
from custom_components.homepower.binary_sensor import GoodTime
from custom_components.homepower.sensor import NextCheap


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
    # (options written by HomePower itself, the warranty samples: kept on the entry as Home Assistant would)
    hass.config_entries = SimpleNamespace(async_entries=lambda d=None: [entry], async_get_known_entry=lambda i: entry,
                                          async_update_entry=lambda e, options=None, **kw: object.__setattr__(
                                              e, "options", MappingProxyType(dict(options or {}))) or True)
    opts = {}

    def save(**kw):
        opts.update(kw)
        coord.apply_settings(dict(opts))
    await mgr.save_device({"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": port}}, new=True)
    await coord.async_refresh()
    now = dt_util.now().replace(hour=20, minute=5, second=0, microsecond=0)
    today = now.strftime("%Y-%m-%d")
    flat = RateTable(peak=0.30, offpeak=0.10, offpeak_start=time(23, 30), offpeak_end=time(5, 30))
    coord._rates = lambda: flat
    sent = []
    hass.services.async_register("notify", "phone", lambda c: sent.append(("phone", dict(c.data))))
    hass.services.async_register("notify", "mobile_app_anna", lambda c: sent.append(("anna", dict(c.data))))
    hass.services.async_register("notify", "mobile_app_ben", lambda c: sent.append(("ben", dict(c.data))))
    save(notify_service="notify.phone")

    # ---- everything off: nothing shown, the sensors unavailable, no heating touched
    assert coord.more_view(now) == {}, coord.more_view(now)
    gt = GoodTime(coord, entry, "cheap"); nc = NextCheap(coord, entry)
    assert not gt.available and gt.is_on is None and not nc.available and nc.native_value is None
    await coord._heat_storage(now, 1000.0, flat)
    await coord._refresh_octopus()
    assert coord.octopus_lines() is None and "today" not in coord._tariff_lines(flat)
    print("off      : nothing shown")

    # ---- the bill check (#410): each cycle records HomePower's import and the supplier's readings
    hass.states.async_set("sensor.import_today", "10.0", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.cost_today", "250", {"unit_of_measurement": "p"})
    save(bill_kwh_entity="sensor.import_today", bill_cost_entity="sensor.cost_today", bill_standing=0.5, bill_drift_pct=10)
    t = coord.meter.totals
    t["grid_in"] = 0.0
    acts = {"a": Actual(online=True, soc=60, power_w=0.0)}
    coord._watch_advice(now, 1000.0, acts, flat)
    t["grid_in"] = 1.0
    hass.states.async_set("sensor.import_today", "11.2", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.cost_today", "286", {"unit_of_measurement": "p"})
    coord._watch_advice(now, 1060.0, acts, flat)
    d = coord.bill.days[today]
    assert round(d["own_kwh"], 2) == 1.0 and round(d["own_cost"], 2) == 0.3 and round(d["sup_kwh"], 2) == 1.2 and round(d["sup_cost"], 2) == 0.36, d
    save(currency="¥")
    for cost in (20_000, 20_480):                        # a day's cost in yen is no misread (#1310)
        hass.states.async_set("sensor.cost_today", str(cost), {"unit_of_measurement": "¥"})
        coord._watch_advice(now, 1060.0, acts, flat)
    assert round(d["sup_cost"], 2) >= 480, d
    save(currency="£")
    for i in range(1, 8):                                # a week of whole days, HomePower 25 % over the meter
        k = (now.date() - timedelta(days=i)).isoformat()
        coord.bill.days[k] = {"own_kwh": 12.5, "own_cost": 2.0, "sup_kwh": 10.0, "sup_cost": 2.5, "own_whole": 1.0, "sup_whole": 1.0}
    v = coord.more_view(now)["bill"]
    assert v["drift"]["kwh_pct"] == 25.0 and v["drift"]["cost_pct"] == 0.0 and v["entity"] == "sensor.import_today", v
    coord._event_state["more_day"] = "x"                 # (the refresh above already looked today, with the check off)
    await coord._advice_messages(now)
    await coord._advice_messages(now)                    # once a day
    bills = [m for _w, m in sent if "grid sensor" in m["message"]]
    assert len(bills) == 1 and "+25%" in bills[0]["message"], sent
    saved_days = {k: dict(v) for k, v in coord.bill.days.items()}
    for i in range(1, 8):                                # the supplier's sensor stopped: too few days to judge, the message stays (#444)
        coord.bill.days[(now.date() - timedelta(days=i)).isoformat()].pop("sup_kwh")
    n = len(sent)
    coord._event_state["more_day"] = "x"
    await coord._advice_messages(now)
    assert coord._event_state.get("billcheck") and len(sent) == n, sent[n:]
    coord.bill.days = saved_days
    for i in range(1, 8):
        coord.bill.days[(now.date() - timedelta(days=i)).isoformat()]["own_kwh"] = 10.2
    coord._event_state["more_day"] = "x"
    await coord._advice_messages(now)
    assert "billcheck" not in coord._event_state and sent[-1][1]["message"].startswith("Resolved: HomePower's grid import"), sent[-1]
    coord._event_state["billcheck"] = "old"
    save(bill_kwh_entity="")
    coord._event_state["more_day"] = "x"
    await coord._advice_messages(now)                    # switched off with a message up: taken down
    assert "billcheck" not in coord._event_state and "bill" not in coord.more_view(now)
    print("bill     :", v["drift"])

    # ---- live Octopus prices (#411)
    pages = {
        "products": {"results": [{"code": "GO-VAR-22-10-14", "display_name": "Octopus Go", "direction": "IMPORT", "available_from": "2022-10-14T00:00:00Z"},
                                 {"code": "IOG-26", "display_name": "Intelligent Octopus Go", "direction": "IMPORT", "available_from": "2020-01-01T00:00:00Z"},
                                 {"code": "VAR-22-11-01", "display_name": "Flexible Octopus", "direction": "IMPORT", "available_from": "2023-03-28T00:00:00Z"},
                                 {"code": "COSY-22-12-08", "display_name": "Cosy Octopus", "direction": "IMPORT", "available_from": "2022-12-13T00:00:00Z"},
                                 {"code": "FLUX-IMPORT-23-02-14", "display_name": "Octopus Flux Import", "direction": "IMPORT", "available_from": "2023-02-14T00:00:00Z"}]},
        "IOG-26/day-unit-rates": {"results": [{"value_inc_vat": 34.16, "valid_from": "2020-01-01T00:00:00Z", "valid_to": None}]},
        "IOG-26/night-unit-rates": {"results": [{"value_inc_vat": 9.9, "valid_from": "2020-01-01T00:00:00Z", "valid_to": None}]},
        "GO-VAR-22-10-14/standard-unit-rates": {"results": [{"value_inc_vat": 9.4, "valid_from": "2020-01-01T00:30:00Z", "valid_to": None}]},
        "GO-VAR-22-10-14/standing-charges": {"results": [{"value_inc_vat": 42.29, "valid_from": "2026-01-01T00:00:00Z", "valid_to": None}]},
        "VAR-22-11-01/standard-unit-rates": {"results": [{"value_inc_vat": 26.6, "valid_from": "2026-01-01T00:00:00Z", "valid_to": None, "payment_method": "DIRECT_DEBIT"}]},
        "VAR-22-11-01/standing-charges": {"results": []},
        "COSY-22-12-08/standard-unit-rates": {"results": []},
    }
    asked = []

    async def fetch(url):
        asked.append(url)
        if "electricity-tariffs" not in url:
            return pages["products"]
        code = url.split("/products/")[1].split("/")[0]
        kind = url.split("/")[-2]
        if code == "FLUX-IMPORT-23-02-14":
            raise RuntimeError("down")
        return pages.get(f"{code}/{kind}", {})
    coord._fetch_json = fetch
    save(octopus_region="C")
    await coord._refresh_octopus()
    assert "/E-1R-GO-VAR-22-10-14-C/" in "".join(asked)
    lines = coord.octopus_lines()
    assert set(lines) == {"Octopus Go", "Flexible Octopus", "Intelligent Octopus Go"} and lines["Intelligent Octopus Go"]["cheap"] == 0.099 and lines["Octopus Go"]["standing"] == 0.4229, lines
    coord.octopus_live["tariffs"]["Damaged"] = "x"           # a damaged saved entry, and a window that is no pair: left out
    coord.octopus_live["tariffs"]["Octopus Go"]["windows"].append("junk")
    lines = coord.octopus_lines()
    assert "Damaged" not in lines and all(len(w) == 2 for w in lines["Octopus Go"]["windows"]), lines
    del coord.octopus_live["tariffs"]["Damaged"]
    coord.octopus_live["tariffs"]["Octopus Go"]["windows"].pop()
    tl = coord._tariff_lines(flat)
    assert "Octopus Go; peak=0.094" in tl and "Flexible Octopus; peak=0.266" in tl, tl
    n = len(asked)
    await coord._refresh_octopus()                       # fresh: not asked again
    assert len(asked) == n
    ov = coord.more_view(now)["octopus"]
    assert ov["region"] == "C" and ov["region_name"] == "London" and ov["tariffs"] == ["Flexible Octopus", "Intelligent Octopus Go", "Octopus Go"] and ov["at"], ov
    save(octopus_region="M")                             # another region: asked at once
    assert coord.octopus_lines() is None and coord.more_view(now)["octopus"]["at"] is None

    async def down(url):
        raise RuntimeError("no network")
    coord._fetch_json = down
    await coord._refresh_octopus()                       # a failed fetch: nothing changes, tried again in ten minutes
    assert coord.octopus_live["region"] == "C"
    coord._fetch_json = fetch
    await coord._refresh_octopus()
    assert coord.octopus_live["region"] == "C"           # (within the ten minutes: not asked)
    coord._octo_checked = -1e18
    pages["GO-VAR-22-10-14/standard-unit-rates"] = {"results": []}
    pages["VAR-22-11-01/standard-unit-rates"] = {"results": []}
    pages["IOG-26/day-unit-rates"] = {"results": []}
    await coord._refresh_octopus()                       # no rate for the day anywhere: what was read before stays
    assert coord.octopus_live["region"] == "C"
    coord._octo_busy = True
    coord._octo_checked = -1e18
    await coord._refresh_octopus()                       # (one already running: not twice)
    coord._octo_busy = False
    save(octopus_region="")
    assert "octopus" not in coord.more_view(now)
    print("octopus  :", sorted(lines))

    # ---- the evening preview (#412)
    coord.plan_calendar = lambda: []
    save(preview_time=(now - timedelta(minutes=2)).strftime("%H:%M"))
    coord._event_state["preview_20000101"] = True         # (an earlier day's marker: cleared)
    n = len(sent)
    await coord._more_messages(now)
    await coord._more_messages(now)                      # once a day
    assert "preview_20000101" not in coord._event_state
    pre = [m for _w, m in sent[n:] if m["message"].startswith("Tonight and tomorrow")]
    assert len(pre) == 1 and "Nothing planned" in pre[0]["message"], sent[n:]
    assert "Tonight and tomorrow" in coord.preview_message(now)
    # what the house takes before the charging begins is bought back with it (#931): of batteries a goal fills, that are read
    from custom_components.homepower.core.goals import Goal
    from custom_components.homepower.core.models import Actual as _Act, Mode as _Mode
    first, was = coord.adapters[0].config, (coord.shown_actuals, coord.goals, coord.profile, coord.adapters, coord.solar_view)
    row = {"start": (now + timedelta(hours=4)).isoformat(), "end": (now + timedelta(hours=5)).isoformat(), "power_w": 1000, "price": 0.1}
    coord.adapters = coord.adapters[:1]
    coord.goals = [Goal(id="n", device_ids=frozenset(), target_soc=100, by=now.time())]
    coord.shown_actuals = lambda: {first.device_id: _Act(online=True, mode=_Mode.AUTO, soc=100)}
    coord.profile = SimpleNamespace(expected_wh=lambda t, h, guess=False: 300.0)
    coord.solar_view = lambda _n: {"remaining_kwh": 0.2}
    kept = coord._given()
    first.extra["control_enabled"] = True
    assert abs(coord._refill_cost(now, [row]) - 0.1 / kept ** 2 * 0.1) < 1e-6, coord._refill_cost(now, [row])
    first.extra["control_enabled"] = False                                   # (monitor-only: never filled, #1241)
    assert coord._refill_cost(now, [row]) == 0.0
    # and the message leaves it out; a paused HomePower and a test run are said
    pv, cal = coord.preview_view, coord.plan_calendar
    from custom_components.homepower.core.plan_calendar import PlanEvent
    for on in (False, True):
        first.extra["control_enabled"] = on
        coord.preview_view = lambda h: {"plan": [{**row, "device_id": first.device_id}]}
        coord.plan_calendar = lambda on=on: [PlanEvent(now + timedelta(hours=4), now + timedelta(hours=5), "A: charge", sent=on)]
        text = coord.preview_message(now)
        assert ("A: charge" in text, "Planned grid charging" in text, "Nothing planned" in text) == (on, on, not on), text
        assert "none of this is sent" not in text
    for paused, dry, words in ((True, False, "HomePower is paused"), (False, True, "This is a test run")):
        mgr.paused = paused
        save(dry_run=dry)
        assert f"{words}: none of this is sent to the batteries." in coord.preview_message(now), words
    mgr.paused = False
    save(dry_run=False)
    coord.preview_view, coord.plan_calendar = pv, cal
    first.extra["control_enabled"] = True
    coord.goals = []
    assert coord._refill_cost(now, [row]) == 0.0
    coord.goals = [Goal(id="n", device_ids=frozenset(), target_soc=100, by=now.time())]
    for acts in ({}, {first.device_id: _Act(online=False, mode=_Mode.AUTO, soc=100)}):
        coord.shown_actuals = lambda acts=acts: acts
        assert coord._refill_cost(now, [row]) == 0.0
    coord.profile = SimpleNamespace(expected_wh=lambda t, h, guess=False: None)
    assert coord._refill_cost(now, [row]) is None
    coord.shown_actuals, coord.goals, coord.profile, coord.adapters, coord.solar_view = was
    save(preview_time=(now + timedelta(hours=2)).strftime("%H:%M"))
    n = len(sent)
    await coord._more_messages(now + timedelta(days=1))  # not its time yet
    assert len(sent) == n
    save(preview_time="")
    print("preview  :", pre[0]["message"][:60])

    # ---- heating and hot water as storage (#413)
    calls = []

    def set_temp(c):
        calls.append(dict(c.data))
        hass.states.async_set(c.data["entity_id"], "heat", {**hass.states.get(c.data["entity_id"]).attributes, "temperature": c.data["temperature"]})
    hass.services.async_register("water_heater", "set_temperature", set_temp)
    hass.states.async_set("water_heater.tank", "eco", {"temperature": 50, "min_temp": 40, "max_temp": 60})
    hass.states.async_set("climate.hall", "heat", {"temperature": None})          # (a heat/cool thermostat: no single target)
    save(heat_entities="water_heater.tank, climate.hall, climate.gone", heat_boost_c=5, heat_cut_c=2)
    coord._cheap_now, coord._paid_now = True, False
    await coord._heat_storage(now, 2000.0, flat)
    await hass.async_block_till_done()
    assert calls == [{"entity_id": "water_heater.tank", "temperature": 55.0}], calls
    hv = coord.more_view(now)["heat"]
    assert hv["held"]["water_heater.tank"] == {"base": 50.0, "set_to": 55.0, "phase": "boost"}, hv
    await coord._heat_storage(now, 2010.0, flat)         # at most once a minute
    coord._cheap_now = False
    agile = RateTable(slots=[Slot(now - timedelta(minutes=30) + timedelta(minutes=30 * i), now + timedelta(minutes=30 * i), 0.45 if i < 6 else 0.2 if i < 44 else 0.05)
                             for i in range(48)])
    coord._rates = lambda: agile
    await coord._heat_storage(now, 2100.0, agile)        # the dearest hours: lowered from the user's own
    await hass.async_block_till_done()
    assert calls[-1] == {"entity_id": "water_heater.tank", "temperature": 48.0}, calls
    coord._rates = lambda: flat
    await coord._heat_storage(now, 2200.0, flat)         # neither: put back
    await hass.async_block_till_done()
    assert calls[-1] == {"entity_id": "water_heater.tank", "temperature": 50.0} and not coord.heat_held, calls
    peak = RateTable(peak=0.29, dear=0.42, dear_windows=[(time(0, 0), time(23, 59))])
    coord._rates, coord._heat_at = (lambda: peak), -1e18
    await coord._heat_storage(now, 2200.0, peak)         # peak hours typed in Settings (#421): lowered there, however close the prices
    await hass.async_block_till_done()
    assert coord.heat_held["water_heater.tank"].phase == "cut" and calls[-1]["temperature"] == 48.0, calls
    coord._rates, coord._heat_at = (lambda: flat), -1e18
    await coord._heat_storage(now, 2200.0, flat)
    await hass.async_block_till_done()
    assert calls[-1]["temperature"] == 50.0 and not coord.heat_held, calls
    coord._cheap_now, n = True, len(calls)
    for paused, dry in ((True, False), (False, True)):   # paused (or safe mode) or a test run: nothing set ...
        coord.manager.paused = paused
        save(dry_run=dry)
        coord._heat_at = -1e18
        await coord._heat_storage(now, 2250.0, flat)
        await hass.async_block_till_done()
        assert len(calls) == n and not coord.heat_held, calls
    save(dry_run=False)
    coord._heat_at = -1e18
    await coord._heat_storage(now, 2250.0, flat)
    await hass.async_block_till_done()
    assert calls[-1]["temperature"] == 55.0, calls
    coord.manager.paused, coord._heat_at = True, -1e18          # ... and what was raised is put back
    await coord._heat_storage(now, 2250.0, flat)
    await hass.async_block_till_done()
    assert calls[-1]["temperature"] == 50.0 and not coord.heat_held, calls
    coord.manager.paused, coord._heat_at = False, -1e18
    await coord._heat_storage(now, 2300.0, flat)
    hass.states.async_set("water_heater.tank", "eco", {"temperature": 58, "min_temp": 40, "max_temp": 60})    # the user's own change
    await coord._heat_storage(now, 2400.0, flat)
    await hass.async_block_till_done()
    assert not coord.heat_held and coord._heat_skip["water_heater.tank"] == "boost" and calls[-1]["temperature"] == 55.0, calls
    await coord._heat_storage(now, 2500.0, flat)         # left alone until the period changes
    coord._cheap_now = False
    await coord._heat_storage(now, 2600.0, flat)
    assert "water_heater.tank" not in coord._heat_skip
    coord._cheap_now = True
    await coord._heat_storage(now, 2700.0, flat)
    await hass.async_block_till_done()
    assert calls[-1] == {"entity_id": "water_heater.tank", "temperature": 60.0}, calls     # (within its range)
    save(heat_entities="climate.hall")                   # no longer chosen: put back
    await coord._heat_storage(now, 2800.0, flat)
    await hass.async_block_till_done()
    assert calls[-1]["temperature"] == 58.0 and not coord.heat_held, calls
    save(heat_entities="water_heater.tank")
    await coord._heat_storage(now, 2900.0, flat)
    await hass.async_block_till_done()
    hass.states.async_set("water_heater.tank", "eco", {"temperature": "junk"})
    await coord._heat_storage(now, 3000.0, flat)         # a target that does not read: nothing done
    hass.states.async_set("water_heater.tank", "eco", {"temperature": 60, "min_temp": 40, "max_temp": 60})
    hass.services.async_register("climate", "set_temperature", lambda c: (_ for _ in ()).throw(RuntimeError("refused")))
    hass.states.async_set("climate.hall", "heat", {"temperature": 20})
    save(heat_entities="water_heater.tank, climate.hall")
    await coord._heat_storage(now, 3100.0, flat)         # a thermostat that refuses: logged, nothing breaks, tried again next time
    assert "climate.hall" not in coord.heat_held and "climate.hall" not in coord._heat_skip, coord.heat_held
    Held = __import__("custom_components.homepower.core.heatstore", fromlist=["x"]).Held
    coord.heat_held["climate.hall"] = Held(20.0, 25.0, "boost")
    hass.states.async_set("climate.hall", "heat", {"temperature": 25})
    coord._cheap_now, coord._heat_at = False, -1e18
    await coord._heat_storage(now, 3120.0, flat)         # ... and one it cannot put back stays its own, to be put back later (#435)
    assert coord.heat_held["climate.hall"] == Held(20.0, 25.0, "boost"), coord.heat_held
    hass.services.async_register("climate", "set_temperature", set_temp)
    coord._heat_at = -1e18
    await coord._heat_storage(now, 3130.0, flat)
    await hass.async_block_till_done()
    assert "climate.hall" not in coord.heat_held and calls[-1] == {"entity_id": "climate.hall", "temperature": 20.0}, calls
    coord._cheap_now, coord._heat_at = True, -1e18
    await coord._heat_storage(now, 3140.0, flat)
    await hass.async_block_till_done()
    assert "climate.hall" in coord.heat_held
    hass.states.async_set("climate.ac", "cool", {"temperature": 24})            # cooling (#433): left alone, not raised while cheap
    hass.states.async_set("climate.hall", "cool", {"temperature": coord.heat_held["climate.hall"].set_to})   # (switched to cooling: put back)
    save(heat_entities="water_heater.tank, climate.hall, climate.ac")
    coord._heat_at = -1e18
    await coord._heat_storage(now, 3150.0, flat)
    await hass.async_block_till_done()
    assert "climate.ac" not in coord.heat_held and "climate.hall" not in coord.heat_held, coord.heat_held
    hass.states.async_set("climate.hall", "heat", {"temperature": 20})
    coord._heat_at = -1e18
    await coord._heat_storage(now, 3160.0, flat)
    assert "climate.hall" in coord.heat_held
    await coord.release_all(closing=True)                # stopping: every target put back
    await hass.async_block_till_done()
    assert {"entity_id": "water_heater.tank", "temperature": 58.0} in calls[-2:] and {"entity_id": "climate.hall", "temperature": 20.0} in calls[-2:] \
        and not coord.heat_held, calls
    coord._closing = False
    coord.heat_held["water_heater.tank"] = __import__("custom_components.homepower.core.heatstore", fromlist=["x"]).Held(50.0, 99.0, "boost")
    hass.states.async_set("water_heater.tank", "eco", {"temperature": 52})
    await coord._release_heat()                          # changed by the user since: left as they set it
    coord.heat_held["water_heater.tank"] = __import__("custom_components.homepower.core.heatstore", fromlist=["x"]).Held(50.0, 55.0, "boost")
    hass.states.async_set("water_heater.tank", "eco", {"temperature": "junk"})
    await coord._release_heat()                          # a target that does not read: not touched, forgotten
    assert not coord.heat_held
    coord.heat_held["water_heater.tank"] = __import__("custom_components.homepower.core.heatstore", fromlist=["x"]).Held(50.0, 55.0, "boost")
    hass.states.async_set("water_heater.tank", "unavailable", {})
    await coord._release_heat()                          # not answering while HomePower stops: put back by the next start (#827)
    assert coord.more_dump()["heat"]["water_heater.tank"]["base"] == 50.0
    hass.states.async_remove("water_heater.tank")
    coord.heat_held["water_heater.tank"] = coord.heat_held.get("water_heater.tank") or __import__("custom_components.homepower.core.heatstore", fromlist=["x"]).Held(50.0, 55.0, "boost")
    await coord._release_heat()                          # gone from Home Assistant: forgotten
    assert not coord.heat_held
    hass.services.async_register("water_heater", "set_temperature", lambda c: (_ for _ in ()).throw(RuntimeError("refused")))
    hass.states.async_set("water_heater.tank", "eco", {"temperature": 55})
    coord.heat_held["water_heater.tank"] = Held(50.0, 55.0, "boost")
    await coord._release_heat()                          # could not be put back: still held, and saved, for the next start (#443)
    assert coord.heat_held["water_heater.tank"] == Held(50.0, 55.0, "boost") and coord.more_dump()["heat"]["water_heater.tank"]["set_to"] == 55.0
    hass.services.async_register("water_heater", "set_temperature", set_temp)
    await coord._release_heat()
    await hass.async_block_till_done()
    assert not coord.heat_held and calls[-1] == {"entity_id": "water_heater.tank", "temperature": 50.0}, calls
    hass.states.async_remove("water_heater.tank")
    # a thermostat taking whole degrees, then switched off while lowered: left alone, and put back once it is on again (#831)
    hass.services.async_register("climate", "set_temperature", set_temp)
    hass.states.async_set("climate.lounge", "heat", {"temperature": 20.5, "target_temp_step": 1, "min_temp": 7, "max_temp": 30})
    save(heat_entities="climate.lounge")
    coord._cheap_now = False
    coord._rates = lambda: agile
    n = len(calls)
    await coord._heat_storage(now, 4000.0, agile)
    await hass.async_block_till_done()
    assert calls[n:] == [{"entity_id": "climate.lounge", "temperature": 19.0}], calls[n:]
    hass.states.async_set("climate.lounge", "off", {"temperature": 19.0, "target_temp_step": 1})
    await coord._heat_storage(now, 4100.0, agile)
    assert coord.heat_held["climate.lounge"].base == 20.5 and len(calls) == n + 1
    await coord._heat_storage(now, 4200.0, agile)       # (off: nothing)
    hass.states.async_set("climate.lounge", "heat", {"temperature": 19.0, "target_temp_step": 1})
    coord.heat_held["climate.lounge"] = __import__("custom_components.homepower.core.heatstore", fromlist=["x"]).Held(19.0, 19.0, "cut")
    await coord._release_heat()                          # (already at the user's own: nothing to send)
    hass.states.async_set("climate.lounge", "off", {"temperature": 18.0})
    coord.heat_held["climate.lounge"] = __import__("custom_components.homepower.core.heatstore", fromlist=["x"]).Held(20.0, 18.0, "cut")
    await coord._release_heat()                          # (switched off: not switched on to put it back, but kept for when it is on)
    await hass.async_block_till_done()
    assert len(calls) == n + 1 and coord.heat_held.pop("climate.lounge").base == 20.0, calls[n:]
    coord._rates = lambda: flat
    save(heat_entities="")
    print("heat     :", [c["temperature"] for c in calls])

    # ---- the good-time sensors (#414)
    save(good_time_sensors=True)
    coord._carbon_lookup = lambda: (lambda t: 100 + (t - now).total_seconds() / 1800)
    coord.last_grid, coord.grid_age_s = -800.0, 5.0
    g = coord.good_time(now)
    assert g["cheap"] is False and g["next_cheap"].hour == 23 and g["green"] is True and g["surplus"] is True, g
    real_gt, coord._good_time = coord._good_time, lambda _now: real_gt(now)       # (at `now`, not whenever the tests run)
    assert gt.available and gt.is_on is False and nc.available and nc.native_value.hour == 23
    assert GoodTime(coord, entry, "surplus").is_on is True
    first = coord.good_time()
    assert coord.good_time() is first                    # (the entities updating together share one look)
    coord._good_cache = (coord._good_cache[0] - 10, first)
    assert coord.good_time() is not first
    # solar the batteries' backup sockets use is not spare (#1302): 800 W of it, 450 W in the house, on the sockets 0 or 500 W
    own = {n: coord.__dict__.get(n) for n in ("_house_now", "_solar_total", "_ports_total_w")}
    coord.last_grid, coord._house_now, coord._solar_total = 0.0, lambda _a: 450, lambda _a: 800.0
    seen = []
    for port in (0.0, 500.0):
        coord._ports_total_w = lambda _a, port=port: port
        seen.append(coord.good_time(now)["surplus"])
    assert seen == [True, False], seen
    for n, f in own.items():
        coord.__dict__.pop(n) if f is None else setattr(coord, n, f)
    coord._rates = lambda: None
    coord._carbon_lookup = lambda: None
    coord.grid_age_s = 1000.0
    g = coord.good_time(now)
    assert g == {"cheap": None, "green": None, "surplus": g["surplus"], "next_cheap": None}, g
    coord._good_cache = None                             # (inputs changed within the cache's few seconds)
    assert GoodTime(coord, entry, "green").is_on is None
    broken = coord.good_time
    coord._good_cache = None
    coord.good_time = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
    assert gt.is_on is None and nc.native_value is None     # a failure: unknown, nothing breaks
    coord.good_time = broken
    coord._rates = lambda: flat
    save(good_time_sensors=False)
    print("goodtime : cheap at", g)

    # ---- dirty or shaded panels (#415)
    mgr.pv_seen.add("a")
    for i in range(1, 57):
        k = (now.date() - timedelta(days=i)).isoformat()
        coord.daily.days[k] = {"pv": 7.0 if i <= 14 else 9.0, "export": 0.0, "import": 0.0, "import_cheap": 0.0, "import_known": 0.0}
        coord.solar_log.days[k] = {"first": 10.0, "hours": None}
    save(soiling_watch=True)
    coord._event_state["more_day"] = "x"
    await coord._more_messages(now.replace(hour=2))      # (at night: not yet)
    assert coord._event_state["more_day"] == "x"
    n = len(sent)
    await coord._more_messages(now)
    soil = [m for _w, m in sent[n:] if "less of the solar forecast" in m["message"]]
    assert len(soil) == 1 and coord.more_view(now)["soiling"]["flagged"], sent[n:]
    for i in range(1, 15):                               # two dull weeks: too few good days to judge, the message stays (#445)
        coord.solar_log.days[(now.date() - timedelta(days=i)).isoformat()]["first"] = 1.0
    n = len(sent)
    coord._event_state["more_day"] = "x"
    await coord._more_messages(now)
    assert coord._event_state.get("soiling") and len(sent) == n, sent[n:]
    for i in range(1, 15):
        coord.solar_log.days[(now.date() - timedelta(days=i)).isoformat()]["first"] = 10.0
    for i in range(1, 15):
        coord.daily.days[(now.date() - timedelta(days=i)).isoformat()]["pv"] = 9.0
    coord._event_state["more_day"] = "x"
    await coord._more_messages(now)
    assert sent[-1][1]["message"].startswith("Resolved: The panels give their usual share"), sent[-1]
    print("soiling  : flagged and cleared")

    # ---- a charge reading that jumps (#416), with the message once a day
    save(gauge_watch=True)
    coord._watch_more(now, 5000.0, {"a": Actual(online=True, soc=40, power_w=0.0)}, 0.3, 0.0)
    coord._watch_more(now, 5010.0, {"a": Actual(online=True, soc=28, power_w=0.0)}, 0.3, 0.0)
    coord._watch_more(now, 5020.0, {"a": Actual(online=True, soc=40, power_w=0.0)}, 0.3, 0.0)
    n = len(sent)
    await coord._more_messages(now)
    jumps = [m for _w, m in sent[n:] if "charge level jumped" in m["message"]]
    assert len(jumps) == 1 and "A's charge level jumped from 40% to 28%" in jumps[0]["message"], sent[n:]
    gv = coord.more_view(now)["gauge"]
    assert gv[-1]["name"] == "A" and gv[-1]["kind"] == "jump", gv
    save(gauge_watch=False)
    coord._watch_more(now, 5030.0, {"a": Actual(online=True, soc=20, power_w=0.0)}, 0.3, 0.0)
    n = len(sent)
    await coord._more_messages(now)                      # off: recorded, not sent
    assert not [m for _w, m in sent[n:] if "jumped" in m["message"]] and "gauge" not in coord.more_view(now)
    print("gauge    :", len(coord.gauge.events), "events")

    # ---- alarm help (#417): the alarm in plain words, and a battery's own Fault status
    st = coord._snap.devices["a"]
    st.actual = Actual(online=True, soc=50, power_w=0.0, alarms=("grid CT failure",), status="fault")
    n = len(sent)
    await coord._check_alerts(10_000.0, coord.adapters)
    msgs = [m["message"] for _w, m in sent[n:]]
    assert "A reports: grid CT failure." in msgs and not any("fault (its own status)" in x for x in msgs), msgs
    await coord._check_alerts(10_001.0, coord.adapters)
    assert coord.devices_view()["a"]["alarm_help"] == {}                          # (alarm help off: the alarm's name only)
    st.actual = Actual(online=True, soc=50, power_w=0.0, status="on_grid")
    await coord._check_alerts(10_002.0, coord.adapters)
    save(alarm_help=True)
    st.actual = Actual(online=True, soc=50, power_w=0.0, alarms=("grid CT failure",), status="fault")
    n = len(sent)
    await coord._check_alerts(20_000.0, coord.adapters)
    await coord._check_alerts(20_100.0, coord.adapters)
    msgs = [m["message"] for _w, m in sent[n:]]
    assert any(x.startswith("A reports: grid CT failure. This means a current clamp") for x in msgs), msgs
    assert any(x.startswith("A reports a fault (its own status).") for x in msgs), msgs
    assert coord.devices_view()["a"]["alarm_help"]["grid CT failure"].startswith("This means"), coord.devices_view()["a"]
    save(alarm_help=False)                               # switched off: the Fault alert clears
    await coord._check_alerts(20_200.0, coord.adapters)
    assert sent[-1][1]["message"].startswith("Resolved: A reports a fault"), sent[-1]
    st.actual = Actual(online=True, soc=50, power_w=0.0)
    await coord._check_alerts(20_300.0, coord.adapters)
    print("alarms   : in plain words")

    # ---- who gets which messages (#418)
    save(notify_routes="urgent: notify.mobile_app_anna, notify.mobile_app_ben\nreports: notify.mobile_app_ben\nother: pushover")
    n = len(sent)
    await coord._notify("offline:a", "A is offline", True)
    await coord._notify("event_summary", "Daily summary", True)
    await coord._notify("peak_import", "standard-rate import", True)          # to Pushover only (none set up: nowhere)
    await coord._notify("event_low", "low", True)                             # no line for heads-ups: the usual service
    who = [(w, m["message"]) for w, m in sent[n:]]
    # (one message's services are sent together, #430: in any order)
    assert sorted(who[:2]) == [("anna", "A is offline"), ("ben", "A is offline")] and who[2:] == [("ben", "Daily summary"), ("phone", "low")], who
    assert all(m["data"]["tag"] == "homepower_alert_offline:a" for _w, m in sent[n:n + 2])
    # Pushover set up as the notify service, an urgent route to a phone and Pushover: Pushover still gets it (not taken as sent)
    ps, coord.pushover_service = coord.pushover_service, lambda: "notify.phone"
    save(notify_routes="urgent: notify.mobile_app_anna, pushover", pushover_on=True)
    n = len(sent)
    await coord._notify("offline:a", "A is offline", False)
    await coord._notify("offline:a", "A is offline", True)
    who = [w for w, _m in sent[n:]]
    assert sorted(who[:2]) == sorted(who[2:]) == ["anna", "phone"], sent[n:]
    assert [m["data"]["priority"] for w, m in sent[n + 2:] if w == "phone"] == [0], sent[n:]
    save(notify_routes="", pushover_on=True)
    n = len(sent)
    await coord._notify("offline:a", "A is offline", False)   # no route: to the notify service, which is Pushover: once
    assert [w for w, _m in sent[n:]] == ["phone"], sent[n:]
    coord.pushover_service = ps
    save(pushover_on=False, notify_routes="urgent: notify.not_there")
    shown = []
    hass.services.async_register("persistent_notification", "create", lambda c: shown.append(dict(c.data)))
    await coord._notify("offline:a", "A is offline again", True)              # a service that fails: said once on screen
    await hass.async_block_till_done()
    assert coord._event_state.get("phone_failed") == "notify.not_there"
    told = [d for d in shown if d.get("notification_id") == "homepower_phone_failed"]
    assert told and "Who gets which messages" in told[0]["message"], shown          # (named where that phone is set, #438)
    save(notify_routes="urgent: notify.not_there, notify.mobile_app_anna")
    await coord._notify("offline:a", "A is offline", False)                   # (#431) another one working: the notice stays
    await coord._notify("offline:a", "A is offline", True)
    assert coord._event_state.get("phone_failed") == "notify.not_there"
    save(notify_routes="")
    await coord._notify("offline:a", "A is offline", False)                   # no longer used anywhere: the notice goes
    assert "phone_failed" not in coord._event_state, coord._event_state.get("phone_failed")

    async def slow(c):                                   # phones slow to answer: sent together, not one after another
        await asyncio.sleep(1.5)
    for svc in ("slow_1", "slow_2", "slow_3"):
        hass.services.async_register("notify", svc, slow)
    save(notify_routes="urgent: notify.slow_1, notify.slow_2, notify.slow_3")
    t0 = asyncio.get_running_loop().time()
    await coord._notify("offline:a", "A is offline", True)
    assert asyncio.get_running_loop().time() - t0 < 3.0      # (one after another: 4.5 s)
    save(notify_routes="")
    await coord._notify("offline:a", "A is offline", False)
    print("routes   :", who)

    # ---- the year in review (#419)
    save(year_report=True)
    coord.ledger.days["2026-03-05"] = {"charged": 5, "discharged": 4, "cost": 1, "value": 5, "bought": 1}
    coord._update_archive(datetime(2026, 3, 20, 9, tzinfo=now.tzinfo))
    jan1 = datetime(2027, 1, 1, 9, tzinfo=now.tzinfo)
    coord._event_state["more_day"] = "x"
    n = len(sent)
    await coord._more_messages(jan1)
    await coord._more_messages(jan1)                     # once
    years = [m for _w, m in sent[n:] if m["message"].startswith("2026 (")]
    assert len(years) == 1, sent[n:]
    assert "2026" in coord.more_view(jan1)["year"], coord.more_view(jan1)
    mid = datetime(2026, 11, 20, 9, tzinfo=now.tzinfo)                            # the month under way, with today in it (#900)
    coord.ledger.days["2026-11-20"] = {"charged": 1.0, "discharged": 1.0, "cost": 0.0, "value": 3.0, "bought": 0.0}
    seen, month = coord.more_view(mid)["year"]["2026"], next(r for r in coord.monthly_reports(mid) if r["month"] == "2026-11")
    assert next(m for m in seen["by_month"] if m["month"] == "2026-11")["saved"] == month["saved"], (seen, month)
    n = len(sent)
    for year, day, late in ((2058, 9, 1), (2059, 20, 1)):                         # off on 1 January: sent late, not after weeks
        await coord._more_messages(datetime(year, 1, day, 9, tzinfo=now.tzinfo))
        assert len([1 for _w, m in sent[n:] if "in 2057" in m["message"] or "in 2058" in m["message"]]) == late, sent[n:]
    coord._event_state.pop("year_sent")
    coord.month_archive.months.clear()
    coord.ledger.days.pop("2026-03-05")
    await coord._more_messages(datetime(2061, 1, 1, 9, tzinfo=now.tzinfo))     # (nothing kept for the year)
    assert sent[-1][1]["message"] == "Nothing was recorded in 2060.", sent[-1]
    save(year_report=False)

    # ---- the clocks change tomorrow (#904): said once from 08:00, not on other days, taken down the day after they have changed
    def told():
        return [m["message"] for _w, m in sent[n:] if m["message"].startswith("The clocks go")]
    n = len(sent)
    save(clock_change_notify=False)
    await coord._more_messages(datetime(2027, 3, 27, 9, tzinfo=now.tzinfo))
    assert not told()                                                             # off unless switched on
    save(clock_change_notify=True)
    for when in (datetime(2027, 3, 26, 9), datetime(2027, 3, 27, 7, 59), datetime(2027, 3, 28, 9)):
        await coord._more_messages(when.replace(tzinfo=now.tzinfo))
    assert not told()
    for when in (datetime(2027, 3, 27, 8), datetime(2027, 3, 27, 20), datetime(2027, 3, 28, 9)):
        await coord._more_messages(when.replace(tzinfo=now.tzinfo))
    assert len(told()) == 1 and "forward 1 hour tomorrow, Sunday 28-03-2027" in told()[0] and coord._event_state["clocks_sent"] == "2027-03-27", told()
    await coord._more_messages(datetime(2027, 3, 29, 0, 1, tzinfo=now.tzinfo))
    assert "clocks_sent" not in coord._event_state
    await coord._more_messages(datetime(2027, 10, 30, 9, tzinfo=now.tzinfo))
    assert len(told()) == 2 and "back 1 hour" in told()[1]
    save(clock_change_notify=False)
    await coord._more_messages(datetime(2027, 10, 30, 10, tzinfo=now.tzinfo))     # switched off: taken down
    assert "clocks_sent" not in coord._event_state
    print("clocks   : told the day before they change")
    print("year     :", years[0]["message"][:60])

    # ---- the live view carries the region names and the panel's settings data; all of it JSON
    json.dumps(coord.view()["advice"])
    # ---- kept over a restart
    coord.heat_held["water_heater.x"] = __import__("custom_components.homepower.core.heatstore", fromlist=["x"]).Held(50.0, 55.0, "boost")
    await mgr.save_runtime()
    mgr2 = HomePowerManager(hass); await mgr2.async_load()
    coord2 = HomePowerCoordinator(hass, entry, mgr2, *mgr2.build())
    assert coord2.bill.days == coord.bill.days and coord2.gauge.events == coord.gauge.events
    assert coord2.month_archive.months == coord.month_archive.months and coord2.heat_held == coord.heat_held
    assert coord2.octopus_live == coord.octopus_live, (coord2.octopus_live, coord.octopus_live)
    coord2.bill.days[today]["own_whole"] = 1.0
    coord2._watch_more(now, 1.0, {}, 0.3, 0.1)          # started again part-way through the day: not a whole day
    assert coord2.bill.days[today]["own_whole"] == 0.0
    coord2._watch_more(now, 2.0, {}, 0.3, 0.1)
    coord2._init_more({"heat": "junk", "octopus": {"tariffs": "x"}})
    assert coord2.heat_held == {} and coord2.octopus_live == {}
    coord.set_config([], [], [])
    assert not any(e["did"] == "a" for e in coord.gauge.events)
    srv.close()
    print("E2E more OK")


asyncio.run(main())
