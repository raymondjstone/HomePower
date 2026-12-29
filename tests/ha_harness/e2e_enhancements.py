"""The enhancements of #121-#126 through a real coordinator: below-zero prices, Intelligent Octopus dispatches, the carbon
forecast (from an entity and from National Grid ESO's API), the day plan's longer look-ahead, and the automation blueprints
validated by Home Assistant itself."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.dirname(__file__)]

import asyncio
import glob
import json
from datetime import time, timedelta
import conftest  # noqa: F401
import _harness  # noqa: F401
import _home
from homeassistant.util import dt as dt_util

from custom_components.homepower.core.engine import DISPATCH_REASON, PAID_REASON
from custom_components.homepower.core.goals import Goal
from custom_components.homepower.core.models import Desired, Mode
from custom_components.homepower.core.schedule import ScheduleEntry

DISPATCH = "binary_sensor.octopus_energy_a_1_intelligent_dispatching"
BASE = dict(price_peak=0.30, price_offpeak=0.07, offpeak_start="00:30", offpeak_end="05:30", offpeak_auto=False)


def slot(start, hours, price):
    return {"start": start.isoformat(), "end": (start + timedelta(hours=hours)).isoformat(), "value_inc_vat": price}


async def dispatches(h):
    hass, coord = h.hass, h.coord
    now = dt_util.utcnow()
    wins = {"planned_dispatches": [{"start": (now - timedelta(minutes=10)).isoformat(), "end": (now + timedelta(minutes=50)).isoformat()}]}
    hass.states.async_set(DISPATCH, "on", wins)
    coord.apply_settings({**BASE})
    assert coord._dispatch_found() == DISPATCH                     # offered in Settings, not used until picked
    assert not coord._dispatching()
    coord.apply_settings({**BASE, "dispatch_entity": DISPATCH})
    assert coord._dispatch_found() == "" and coord._dispatching()
    assert coord._rates().price_at(now) == 0.07                   # the dispatch is on the cheap rate
    h.fakes["a"].put(10008, 500)                                  # discharging (into the car)
    await coord.async_refresh()
    st = coord._snap.devices["a"]
    assert st.desired == Desired(Mode.HOLD) and DISPATCH_REASON in st.reason, (st.desired, st.reason)
    h.fakes["a"].put(10008, -1500)                                # charging itself: left to it
    await coord.async_refresh()
    assert DISPATCH_REASON not in coord._snap.devices["a"].reason
    # the entity off but now inside a dispatch it lists: still running
    hass.states.async_set(DISPATCH, "off", wins)
    assert coord._dispatching()
    hass.states.async_set(DISPATCH, "off", {})
    assert not coord._dispatching()
    # it drops out while on: still running for a while, and the slots it listed stand (#853)
    from custom_components.homepower import coord_prices as CP
    hass.states.async_set(DISPATCH, "on", wins)
    assert coord._dispatching() and coord._dispatches()
    hass.states.async_set(DISPATCH, "unavailable", {})
    assert coord._dispatching() and coord._dispatches() and coord._rates().price_at(now) == 0.07
    coord._event_seen[DISPATCH] -= CP.EVENT_LOST_S
    assert coord._dispatching()                                   # (now is inside one it listed)
    hass.states.async_remove(DISPATCH)
    coord._dispatch_last = ("binary_sensor.other", coord._dispatch_last[1])
    assert not coord._dispatching() and coord._dispatches() == []
    # a rates sensor and no cheap rate typed in: the cheapest coming slot is the dispatch's price
    hass.states.async_set(DISPATCH, "on", wins)
    hass.states.async_set("sensor.agile", "20", {"rates": [slot(now - timedelta(minutes=30), 0.5, 20.0), slot(now, 0.5, 25.0), slot(now + timedelta(hours=2), 0.5, 12.0)]})
    coord.apply_settings({"rates_entity": "sensor.agile", "offpeak_auto": False, "dispatch_entity": DISPATCH})
    assert coord._rates().price_at(now + timedelta(minutes=5)) == 12.0
    # a plain price-now sensor: no table to take the cheap rate from, so the dispatch is not priced
    hass.states.async_set("sensor.agile", "20", {})
    assert coord._rates().price_at(now + timedelta(minutes=40)) is None
    # prices that are all in the past: nothing says what the cheap rate is, so the table is left as it is
    hass.states.async_set("sensor.agile", "20", {"rates": [slot(now - timedelta(hours=5), 0.5, 20.0)]})
    assert coord._rates().price_at(now) is None
    hass.states.async_set(DISPATCH, "off", {})
    print("dispatch : priced cheap, batteries held, found for Settings")


async def paid(h):
    hass, coord = h.hass, h.coord
    hass.states.async_set("sensor.price", "-0.05", {})
    coord.apply_settings({"rates_entity": "sensor.price", "offpeak_auto": False, "paid_import": True, "rates_unit": "main"})
    await coord.async_refresh()
    st = coord._snap.devices["a"]
    assert st.desired.mode is Mode.CHARGE and st.desired.target_soc == 100 and st.reason.startswith(PAID_REASON), (st.desired, st.reason)
    assert coord._paid_now is True
    # known ahead, it is in the look-ahead (#951): the half-hour after next
    at = dt_util.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    hass.states.async_set("sensor.price", "0.2", {"rates": [{"start": (at + timedelta(minutes=30 * i)).isoformat(), "end": (at + timedelta(minutes=30 * i + 30)).isoformat(),
                                                             "value_inc_vat": -0.05 if i == 2 else 0.2} for i in range(-3, 8)]})
    said = [x for x in coord.preview_view(24)["segments"]["a"] if x["source"] == PAID_REASON]
    assert [(x["start"], x["end"], x["mode"]) for x in said] == [((at + timedelta(hours=1)).isoformat(), (at + timedelta(hours=1.5)).isoformat(), "charge")], said
    coord.apply_settings({"rates_entity": "sensor.price", "offpeak_auto": False, "paid_import": False, "rates_unit": "main"})
    await coord.async_refresh()
    assert not coord._snap.devices["a"].reason.startswith(PAID_REASON) and coord._paid_now is False
    print("paid     : below-zero price charges to full, only when switched on")


async def carbon(h):
    hass, coord = h.hass, h.coord
    now = dt_util.utcnow()
    lo = now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0)
    hass.states.async_set("sensor.ci", "180", {"forecast": [{"from": lo.isoformat(), "to": (lo + timedelta(minutes=30)).isoformat(), "intensity": 180},
                                                            {"from": (lo + timedelta(hours=3)).isoformat(), "intensity": 60}]})
    coord.apply_settings({**BASE, "carbon_entity": "sensor.ci", "carbon_weight": 50})
    view = coord._carbon_view(now)
    assert view["now"] == 180 and view["greenest"]["g"] == 60, view
    assert coord._carbon_lookup()(now) == 180
    for state, want in (("150", [150.0]), ("5000", []), ("x", [])):          # a plain sensor: the intensity now
        hass.states.async_set("sensor.ci", state, {})
        assert [s.price for s in coord._carbon_slots()] == want, state
    hass.states.async_set("sensor.ci", "150", {"forecast": [{"from": (now - timedelta(hours=5)).isoformat(), "intensity": 99}]})
    assert coord._carbon_view(now) == {"now": None, "greenest": None}     # a forecast that has ended
    # National Grid ESO's API (switched on, no entity)
    calls = []

    async def fetch(url):
        calls.append(url)
        return {"data": [{"from": lo.strftime("%Y-%m-%dT%H:%MZ"), "to": (lo + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%MZ"),
                          "intensity": {"forecast": 210, "actual": None, "index": "high"}}]}
    coord._fetch_json = fetch
    coord.apply_settings({**BASE, "carbon_online": True, "carbon_weight": 100})
    await coord._refresh_carbon()
    assert calls and calls[0].startswith("https://api.carbonintensity.org.uk/intensity/") and coord._carbon_slots()[0].price == 210
    await coord._refresh_carbon()
    assert len(calls) == 1                                               # not again within 30 minutes
    coord._carbon_checked = -1e9

    async def broken(url):
        raise OSError("no network")
    coord._fetch_json = broken
    await coord._refresh_carbon()
    assert coord._carbon_slots()[0].price == 210                         # kept what it had
    await coord.async_refresh()                                          # the engine is given the forecast
    coord.apply_settings({**BASE})
    assert coord._carbon_slots() == [] and coord._carbon_view(now) is None and coord._carbon_lookup() is None
    await coord._refresh_carbon()                                        # off: nothing fetched
    print("carbon   : entity, plain sensor, National Grid ESO's API, kept on failure")


async def horizon(h):
    coord = h.coord
    now = dt_util.now()
    coord.apply_settings({**BASE, "export_discharge": True})
    keep_goals, keep_sched = coord.goals, coord.schedules
    coord.goals, coord.schedules = [], []
    assert coord._plan_horizon(now) == 48.0
    await coord.async_refresh()
    assert coord.day_plan is not None and coord.day_plan.horizon_h == 48.0
    coord.goals = [Goal("g", frozenset(), 90, (now + timedelta(hours=30)).time())]
    assert 24.0 <= coord._plan_horizon(now) <= 48.0
    coord.goals = [Goal("g", frozenset(), 90, time(7), source="solar")]       # solar only: refills nothing from the grid
    assert coord._plan_horizon(now) == 48.0
    coord.schedules = [ScheduleEntry("s", frozenset(), time(1), time(2), Desired(Mode.CHARGE, 1000))]
    assert coord._plan_horizon(now) == 24.0
    coord.goals, coord.schedules = keep_goals, keep_sched
    coord.apply_settings({**BASE})
    print("horizon  : 48 h with nothing refilling sooner, 24 h with a charge schedule")


async def blueprints(h):
    from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
    from homeassistant.components.blueprint.schemas import BLUEPRINT_SCHEMA
    from homeassistant.helpers import config_validation as cv
    from homeassistant.util.yaml import load_yaml

    given = {"battery": "sensor.homepower_home_battery", "price": "sensor.homepower_electricity_price_now", "notify": "notify.persistent_notification",
             "loads": ["switch.dishwasher"], "trigger_entity": "input_boolean.maintenance"}
    files = sorted(glob.glob(os.path.join(ROOT, "blueprints", "automation", "homepower", "*.yaml")))
    assert len(files) == 3
    made = {}
    for path in files:
        bp = Blueprint(load_yaml(path), path=path, expected_domain="automation", schema=BLUEPRINT_SCHEMA)
        cfg = BlueprintInputs(bp, {"use_blueprint": {"path": os.path.basename(path), "input": {k: v for k, v in given.items() if k in bp.inputs}}}).async_substitute()
        cfg = json.loads(json.dumps(cfg))
        assert all(t["trigger"] in ("state", "numeric_state") for t in cfg["triggers"])
        cv.SCRIPT_SCHEMA(cfg["actions"])
        if "conditions" in cfg:
            cv.CONDITIONS_SCHEMA(cfg["conditions"])
        made[os.path.basename(path)] = {**cfg, "alias": os.path.basename(path)}
    print("blueprint: all three valid in Home Assistant")
    await blueprints_run(h, made)


async def blueprints_run(h, made):
    """#761: run in Home Assistant. A price sensor unavailable for a moment switches nothing off and sends nothing twice."""
    from homeassistant import loader
    from homeassistant.helpers import condition, config_validation as cv, script, trigger

    hass, sent, switched = h.hass, [], []

    async def notify(call):
        sent.append(call.data["message"])

    async def turn(call):
        for eid in call.data["entity_id"]:
            switched.append((call.service, eid))
            hass.states.async_set(eid, call.service[5:])
    hass.services.async_register("notify", "persistent_notification", notify)
    for s in ("turn_on", "turn_off"):
        hass.services.async_register("homeassistant", s, turn)
    price, bat, load = "sensor.homepower_electricity_price_now", "sensor.homepower_home_battery", "switch.dishwasher"

    async def at(value):
        hass.states.async_set(price, value)
        for _ in range(12):
            await asyncio.sleep(0)
        await asyncio.sleep(0.05)
    hass.states.async_set(bat, "20")
    hass.states.async_set(load, "on")
    await at("0.25")
    if loader.DATA_INTEGRATIONS not in hass.data:
        loader.async_setup(hass)
    for helper in (trigger, condition):          # (as Home Assistant's own start does: newer releases need it, 2026.12)
        await helper.async_setup(hass)
    stops = []

    async def start(cfg):
        """What the automation component does with one: its triggers, conditions and (one run at a time) its actions."""
        variables = cfg.get("variables") or {}
        checks = [await condition.async_from_config(hass, await condition.async_validate_condition_config(hass, c))
                  for c in cv.CONDITIONS_SCHEMA(cfg.get("conditions") or [])]
        runs = script.Script(hass, await script.async_validate_actions_config(hass, cv.SCRIPT_SCHEMA(cfg["actions"])),
                             cfg["alias"], "automation", script_mode="single", max_exceeded="SILENT")

        async def fired(run_variables, context=None):
            given = {**variables, **run_variables}
            if all((c.async_check(variables=given) if hasattr(c, "async_check") else c(hass, given)) for c in checks):
                hass.async_create_task(runs.async_run(given, context))
        stops.append(await trigger.async_initialize_triggers(
            hass, await trigger.async_validate_trigger_config(hass, cv.TRIGGER_SCHEMA(cfg["triggers"])), fired, "automation",
            cfg["alias"], lambda *a, **k: None))
    await start(made["paid_to_import.yaml"])
    await start(made["low_before_dear.yaml"])
    await at("unavailable")
    await at("0.25")
    assert sent == [] and switched == [], (sent, switched)
    hass.states.async_set(load, "off")
    await at("-0.02")
    assert len(sent) == 1 and "paid" in sent[0] and switched == [("turn_on", load)], (sent, switched)
    await at("unavailable")
    await at("-0.01")
    assert len(sent) == 1 and len(switched) == 1, (sent, switched)
    await at("0.1")
    assert switched[1:] == [("turn_off", load)], switched
    await at("0.35")
    assert len(sent) == 2 and "dear period" in sent[1], sent
    await at("unavailable")
    await at("0.35")
    assert len(sent) == 2, sent
    hass.states.async_set(load, "on")                    # already on by the user's own hand: not switched off after
    await at("-0.02")
    await at("unavailable")
    await at("-0.02")
    await at("0.1")
    assert len(switched) == 2 and len(sent) == 3, (sent, switched)
    # the message's action is gone (a phone removed): what was chosen is still switched on, and off again (#1094)
    hass.states.async_set(load, "off")
    await at("0.1")
    switched.clear()
    hass.services.async_remove("notify", "persistent_notification")
    await at("-0.02")
    assert switched == [("turn_on", load)], switched
    await at("0.1")
    assert switched[1:] == [("turn_off", load)], switched
    for stop in stops:
        stop()
    print("blueprint: run in Home Assistant; a sensor's blip changes nothing")


async def anker_sensors():
    """Anker's published readings as sensors (#129): which batteries get which, with real values through the coordinator."""
    from custom_components.homepower import sensor

    async def made_for(kind):
        h = await _home.Home().start(batteries=("a",), kind=kind)
        fake = h.fakes["a"]
        fake.inp[10000] = 1; fake.inp[10015] = 96
        for a, v in ((10022, 12345), (10024, 11000), (10026, 30000), (10030, 5000), (10034, 7000)):
            fake.put(a, v)
        fake.put(10233, 120)
        await h.coord.async_refresh()
        await h.coord.async_refresh()           # a lifetime total is taken once a second read agrees with the first
        made = []
        h.entry.runtime_data.coordinator = h.coord
        h.entry.async_on_unload = lambda f: None
        await sensor.async_setup_entry(h.hass, h.entry, made.extend)
        return h, {type(e).__name__ + (f":{e._key}" if hasattr(e, "_key") else "") + (f":{e._way}" if hasattr(e, "_way") else ""): e for e in made}

    h, ents = await made_for("anker_solarbank_max_ac")
    try:
        assert ents["AnkerTotal:charge"].native_value == 1234.5 and ents["AnkerTotal:grid_out"].native_value == 700.0, ents["AnkerTotal:charge"].native_value
        assert ents["OperatingStatus"].native_value == "on_grid" and "BackupPortPower" not in ents and "HeatingPower" in ents
        assert h.coord.view()["devices"]["a"]["backup_w"] is None        # a model without the port: no backup power (#316)
        assert ents["HousePower"].native_value is None or isinstance(ents["HousePower"].native_value, int)
    finally:
        await h.stop()
    h, ents = await made_for("anker_e5000_pro")
    try:
        assert ents["BackupPortPower"].native_value == 120.0 and not any(k.startswith("AnkerTotal") for k in ents)
        assert ents["AvailablePower:charge"].native_value == 3600.0
        assert h.coord.view()["devices"]["a"]["backup_w"] == 120.0     # the panel's socket icon: the backup port in use (#316)
    finally:
        await h.stop()
    print("anker    : totals on the published models only, backup port on the E5000 Pro, status and power limits on all")


async def main():
    await anker_sensors()
    h = await _home.Home().start(batteries=("a",))
    try:
        await dispatches(h)
        await paid(h)
        await carbon(h)
        await horizon(h)
        await blueprints(h)
    finally:
        await h.stop()
    print("E2E ENHANCEMENTS OK")


asyncio.run(main())
