"""The loads HomePower switches (heating targets, appliance runs, the spare solar load) with devices that answer late, are
switched off by hand or are not there yet: days of minutes through the real coordinator, the end state checked (#831-#834)."""
from _home import Home
import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from custom_components.homepower.core import appliance as ap, curtail
from custom_components.homepower.core.heatstore import Held
from custom_components.homepower.core.models import Actual
from custom_components.homepower.core.rates import Slot

T0 = datetime(2026, 11, 2, 12, tzinfo=timezone.utc)


class Rates:
    """Dear from 16:00 to 19:00 each day, cheap otherwise."""
    windows, dear = (), None

    def __init__(self, day):
        self.slots = [Slot(day + timedelta(hours=k), day + timedelta(hours=k + 1), 0.30 if k % 24 in (16, 17, 18) else 0.10) for k in range(48)]

    def slots_between(self, a, b):
        return [x for x in self.slots if x.end > a and x.start < b]


class Thermostat:
    """Its user wants 20 degrees all along. A new target shows `lag` seconds after it was sent."""

    def __init__(self, hass, ent, lag, loses=0, times_out=False):
        self.times_out = times_out
        self.hass, self.ent, self.lag, self.loses = hass, ent, lag, loses
        self.target, self.mode, self.sent, self.now = 20.0, "heat", [], T0
        hass.services.async_register("climate", "set_temperature", self.set)
        self.show()

    def set(self, call):
        t = call.data["temperature"]
        if t == 20.0 and self.loses:          # a put-back its cloud accepts and forgets
            self.loses -= 1
            return
        self.sent.append((self.now + timedelta(seconds=self.lag), t))
        if self.times_out and t != 20.0:      # it arrives, but no answer comes in time (#1149)
            raise RuntimeError("timed out")

    def show(self):
        while self.sent and self.sent[0][0] <= self.now:
            self.target = self.sent.pop(0)[1]
        self.hass.states.async_set(self.ent, self.mode, {"temperature": self.target, "min_temp": 5, "max_temp": 30, "target_temp_step": 0.5})


async def heating(h):
    c, hass = h.coord, h.hass
    c._price_now = lambda r, n: next(x.price for x in r.slots if x.start <= n < x.end)
    c._unit = lambda r: "GBP/kWh"
    for lag in (0, 90, 600):
        for off_at_night in (False, True):
            for loses in (0, 1, "times out"):
                dev = Thermostat(hass, "climate.t", lag, 0 if loses == "times out" else loses, loses == "times out")
                c.settings = replace(c.settings, heat_entities=(dev.ent,), heat_boost_c=3.0, heat_cut_c=2.0)
                c.heat_held.clear(), c._heat_skip.clear(), c._heat_sent.clear(), c._heat_maybe.clear()
                c._heat_at, seen = -1e18, set()
                for i in range(2 * 24 * 60):
                    n = dev.now = T0 + timedelta(minutes=i + 1)
                    hh = n.hour + n.minute / 60
                    dev.mode = "off" if off_at_night and 4 <= hh < 7 else "heat"
                    dev.show()
                    seen.add(dev.target)
                    c._cheap_now, c._paid_now = 0.5 <= hh < 5.5, False
                    await c._heat_storage(n, i * 60.0, Rates(n.replace(hour=0, minute=0)))
                    await hass.async_block_till_done()
                assert dev.target == 20.0 and seen == {18.0, 20.0, 23.0}, (lag, off_at_night, loses, dev.target, seen)
                assert not c.heat_held, c.heat_held
    # stopping while the thermostat does not show the raised target yet: put back all the same
    dev = Thermostat(hass, "climate.t", 90)
    c.heat_held[dev.ent], c._heat_sent[dev.ent] = Held(20.0, 23.0, "boost"), (20.0, 0.0, None)
    await c._release_heat()
    assert [t for _, t in dev.sent] == [20.0] and not c.heat_held, dev.sent
    # ... and the next start, while it still shows the raised one, does not take that for the user's own (#832)
    dev.target, dev.sent = 23.0, []
    dev.show()
    c.heat_held[dev.ent] = Held(20.0, 23.0, "boost")
    c._heat_sent.clear()
    await c._release_heat()
    saved = json.loads(json.dumps(c.more_dump()))
    assert saved["heat_sent"] == {dev.ent: {"before": 23.0, "held": {"base": 20.0, "set_to": 23.0, "phase": "boost"}}} and not saved["heat"], saved
    dev.sent, dev.now = [], T0
    c._init_more(saved)
    c._cheap_now = True
    for i in range(20):                                       # it was lost on its way: waited for, then put back (here: raised) again
        dev.now = T0 + timedelta(minutes=i)
        dev.show()
        await c._heat_storage(dev.now, i * 60.0, Rates(T0.replace(hour=0)))
        await hass.async_block_till_done()
    assert dev.target == 23.0 and c.heat_held[dev.ent].base == 20.0 and not dev.sent, (dev.target, c.heat_held)
    # stopped before the raised target had shown at all: it shows first, late, and is still not the user's own (#1321)
    dev.target, dev.mode, c._cheap_now = 20.0, "heat", False
    dev.sent = [(T0 + timedelta(minutes=3), 23.0), (T0 + timedelta(minutes=10), 20.0)]
    c._init_more({**saved, "heat_sent": {dev.ent: {"before": 20.0, "held": {"base": 20.0, "set_to": 23.0, "phase": "boost"}}}})
    for i in range(40):
        dev.now, c._cheap_now = T0 + timedelta(minutes=i), 5 <= i < 30
        dev.show()
        await c._heat_storage(dev.now, 1e6 + i * 60.0, Rates(T0.replace(hour=0)))
        await hass.async_block_till_done()
        assert dev.ent not in c.heat_held or c.heat_held[dev.ent].base == 20.0, (i, c.heat_held)
    dev.now = T0 + timedelta(minutes=60)
    dev.show()
    assert dev.target == 20.0 and not c.heat_held, (dev.target, c.heat_held)
    dev.target, dev.sent, c._cheap_now = 23.0, [], True
    dev.show()
    c._init_more({**saved, "heat_sent": {dev.ent: {"before": "x"}, 5: {}, "climate.gone": {"before": 19}}})
    assert set(c._heat_sent) == {"climate.gone"}              # damaged ones dropped
    # one that timed out is known over a restart; damaged ones, and those of a heater that is gone, are dropped
    kept = {"base": 20.0, "set_to": 23.0, "phase": "boost"}
    c._init_more({**c.more_dump(), "heat_maybe": {dev.ent: kept, "climate.gone": kept, "x": {}, 5: kept}})
    assert json.loads(json.dumps(c.more_dump()))["heat_maybe"] == {dev.ent: kept, "climate.gone": kept}
    c.heat_held.clear()
    c._heat_at = -1e18
    await c._heat_storage(dev.now, 5000.0, Rates(T0.replace(hour=0)))
    assert "climate.gone" not in c._heat_sent and not c._heat_maybe
    assert c.heat_held[dev.ent].base == 20.0 and dev.target == 23.0, c.heat_held
    c.settings = replace(c.settings, heat_entities=())
    print("heating  : the user's own target is back after every day, late or switched off")


async def runs(h):
    c, hass = h.coord, h.hass
    state = {"on": False}

    def switch(on):
        def f(call):
            state["on"] = on
            hass.states.async_set("switch.w", "on" if on else "off")
        return f
    hass.services.async_register("homeassistant", "turn_on", switch(True))
    hass.services.async_register("homeassistant", "turn_off", switch(False))
    switch(False)(None)
    c._replan = lambda now: False

    def plan(starts):
        c.appliances.clear()
        for k, at in enumerate(starts):
            c.appliances[str(k)] = ap.Run(str(k), "switch.w", 60, (T0 + timedelta(hours=9)).isoformat(), (T0 + timedelta(minutes=at)).isoformat(), 1.0)
    for starts, minutes in (((0, 60), 120), ((60, 0), 120), ((0, 30), 90), ((0, 0), 60)):
        plan(starts)
        on = 0
        for m in range(200):
            await c._run_appliances(T0 + timedelta(minutes=m))
            on += state["on"]
        assert on == minutes and all(r.state == "done" for r in c.appliances.values()), (starts, on, c.appliances)
    plan((0, 0))                                              # one of two cancelled: the other keeps the switch on
    await c._run_appliances(T0)
    await c.cancel_appliance("0")
    assert state["on"] and c.appliances["0"].note == "cancelled"
    c.appliances["0"].state, c.appliances["0"].note = "stopping", "cancelled, but could not switch off"
    c._off_tried().clear()
    await c._run_appliances(T0 + timedelta(minutes=2))        # one still to be switched off: over, now that another run needs it
    assert state["on"] and (c.appliances["0"].state, c.appliances["0"].note) == ("done", "cancelled"), c.appliances
    # cancelled while its slow switch is still being switched on: off again, and it stays cancelled (#1083)
    for ends, others in ((True, False), (False, False), (True, True)):
        plan((0, 90))
        switch(False)(None)
        asked, go = asyncio.Event(), asyncio.Event()

        async def slow_on(call):
            asked.set()
            await go.wait()
            if not ends:
                raise RuntimeError("no such plug")
            switch(True)(call)
        hass.services.async_register("homeassistant", "turn_on", slow_on)
        cycle = asyncio.create_task(c._run_appliances(T0))
        await asked.wait()
        await c.cancel_appliance("0")
        if others:
            c.appliances["1"].state = "running"                   # another run needs the switch on meanwhile
        go.set()
        await cycle
        assert (c.appliances["0"].state, c.appliances["0"].note) == ("done", "cancelled") and state["on"] is others, (ends, others, state, c.appliances["0"])
    plan((0,))                                                # ... and will not switch off either: tried again until it does
    asked.clear()
    go.clear()
    ends = True
    cycle = asyncio.create_task(c._run_appliances(T0))
    await asked.wait()
    await c.cancel_appliance("0")
    hass.services.async_remove("homeassistant", "turn_off")
    go.set()
    await cycle
    assert c.appliances["0"].state == "stopping" and c.appliances["0"].note.startswith("cancelled, but could not switch off"), c.appliances["0"]
    hass.services.async_register("homeassistant", "turn_off", switch(False))
    c._off_tried().clear()
    await c._run_appliances(T0 + timedelta(minutes=2))
    assert (c.appliances["0"].state, c.appliances["0"].note, state["on"]) == ("done", "cancelled", False), c.appliances["0"]
    c.appliances.clear()
    print("runs     : two with one switch last to the end of the later one")


async def run_and_sun(h):
    """One switch (an immersion heater) for both an appliance run and the spare solar: on until the last of them is over (#840)."""
    c, hass, on = h.coord, h.hass, {"v": False}
    c.shown_actuals = lambda: {"a": Actual(online=True, soc=99, power_w=0.0)}
    c._replan = lambda now: False
    hass.services.async_register("homeassistant", "turn_on", lambda call: on.__setitem__("v", True))
    hass.services.async_register("homeassistant", "turn_off", lambda call: on.__setitem__("v", False))
    c.settings = replace(c.settings, divert_entity="switch.i", divert_export_w=500, divert_min_soc=50)
    for sun_ends, last in ((60, 100), (160, 162)):               # the run from minute 40 to 100, the sun from minute 10
        c.diverter = type(c.diverter)()
        c._divert_told_off.clear()
        c.appliances.clear()
        c.appliances["r"] = ap.Run("r", "switch.i", 60, (T0 + timedelta(hours=9)).isoformat(), (T0 + timedelta(minutes=40)).isoformat(), 0.1)
        minutes = []
        for s in range(0, 200 * 60, 10):
            hass.states.async_set("switch.i", "on" if on["v"] else "off")
            await c._run_appliances(T0 + timedelta(seconds=s))
            await c._divert(1e4 + s, {}, -2000.0 if 600 <= s < sun_ends * 60 else 900.0)
            await hass.async_block_till_done()
            if on["v"]:
                minutes.append(s / 60)
        assert minutes[0] == 12 and last - 1 < minutes[-1] <= last + 1 and len(minutes) == round((minutes[-1] - minutes[0]) * 6) + 1, (sun_ends, minutes[0], minutes[-1])
        assert c.appliances["r"].state == "done" and not c.diverter.on and not h.mgr.divert_on
    # its diverter's power: all it takes while the run has it on, back to its lowest afterwards
    power = []
    hass.services.async_register("number", "set_value", lambda call: power.append(call.data["value"]))
    c.settings = replace(c.settings, divert_power_entity="number.d")
    for state, now, want in (("running", 5e4, 3000), ("done", 5.1e4, 0)):
        c.appliances["r"].state = state
        hass.states.async_set("number.d", "0" if state == "running" else "3000", {"min": 0, "max": 3000, "step": 50})
        await c._divert(now, {}, 900.0)
        await hass.async_block_till_done()
        assert power[-1] == want, power
    c.settings = replace(c.settings, divert_power_entity="")
    # stopping HomePower: a run's switch is left on (the run goes on after the restart), the spare solar's is not
    for running in (True, False):
        c.appliances["r"].state = "running" if running else "done"
        c.diverter.on, h.mgr.divert_on, c._divert_entity, on["v"] = True, "switch.i", "switch.i", True
        await c._release_diverter()
        assert on["v"] is running and not c.diverter.on and not h.mgr.divert_on
    c.appliances.clear()
    c._divert_told_off.clear()
    c.settings = replace(c.settings, divert_entity="")
    print("both     : one switch for a run and the spare solar stays on until both are over")


async def spare_solar(h):
    c, hass = h.coord, h.hass
    c.settings = replace(c.settings, divert_entity="switch.w2", divert_export_w=500, divert_min_soc=50)
    full = {"a": Actual(online=True, soc=99, power_w=0.0)}
    c.shown_actuals = lambda: full
    for s in range(0, 300, 10):
        await c._divert(1000.0 + s, full, -2000.0)
    assert not c.diverter.on                                  # its integration is not loaded yet
    hass.states.async_set("switch.w2", "off")
    for s in range(300, 600, 10):
        await c._divert(1000.0 + s, full, -2000.0)
    assert c.diverter.on
    print("solar    : a load that is not there yet is switched on once it is")


async def diverter(h):
    """A diverter that follows the spare solar, with a grid meter that reads seldom or shows its reading late (#838)."""
    c, hass = h.coord, h.hass
    full = {"a": Actual(online=True, soc=99, power_w=0.0)}
    c.shown_actuals = lambda: full
    taken = c._grid_taken
    dev = {"p": 0.0, "on": False}
    hass.services.async_register("number", "set_value", lambda call: dev.__setitem__("p", call.data["value"]))
    hass.services.async_register("homeassistant", "turn_on", lambda call: dev.__setitem__("on", True))
    hass.services.async_register("homeassistant", "turn_off", lambda call: dev.__setitem__("on", False))
    for every, late, told, least in ((10, 0, True, 0), (10, 20, True, 0), (10, 20, False, 0), (10, 30, False, 0), (30, 0, True, 0), (60, 20, True, 0), (10, 10, False, 1400)):
        c.settings = replace(c.settings, divert_entity="switch.i", divert_power_entity="number.d", divert_export_w=500, divert_min_soc=50)
        c.diverter = type(c.diverter)()
        c._divert_set_at, reading = -1e18, (0.0, 0.0)
        dev.update(p=float(least), on=False)
        history, bought, spare, moves = [], 0.0, 0.0, 0
        for s in range(0, 7200, 10):
            sun = 1500.0 if s < 3000 else 2500.0 if s < 5000 else 1800.0
            history.append((dev["p"] if dev["on"] else 0.0) - sun)
            if s % every == 0:
                reading = (history[max(0, len(history) - 1 - late // 10)], s - (late if told else 0))
            if s > 300:
                bought, spare = bought + max(0.0, history[-1]) / 360, spare + max(0.0, -history[-1]) / 360
            hass.states.async_set("switch.i", "on" if dev["on"] else "off")
            hass.states.async_set("number.d", str(dev["p"]), {"min": least, "max": 3000, "step": 50, "unit_of_measurement": "W"})
            c._grid_taken = lambda clock, at=reading[1], s=s: (s - at, clock, 0.0)
            was = dev["p"]
            await c._divert(float(s), full, reading[0])
            await hass.async_block_till_done()
            moves += dev["p"] != was
        assert dev["on"] and dev["p"] == 1800 and moves <= 5, (every, late, told, least, dev, moves)
        assert bought < 40 and spare < 40, (every, late, told, least, bought, spare)          # (of about 3,900 Wh)
    c._grid_taken, c.settings = taken, replace(c.settings, divert_entity="", divert_power_entity="")
    print("diverter : settles at the spare solar, however late the meter")


async def solar_limit(h):
    """800 W of plug-in solar, the house using 150 W, exporting costing money for two hours in the middle."""
    from custom_components.homepower.meter_sources import EntityMeterSource

    c, hass = h.coord, h.hass
    dev = {"limit": 800.0, "sent": [], "now": 0.0, "sets": 0, "loses": 0}
    cfg = {"meter_id": "pv", "name": "Balcony", "kind": "entities", "limit_entity": "number.pv", "rated_w": 800,
           "channels": [{"key": "solar", "role": "solar", "entity": "sensor.pv"}]}

    def solar():
        return min(800.0, dev["limit"])
    c._curtail_grid = lambda: 150.0 - solar()
    c._price_now = lambda rates, now: None
    c.settings = replace(c.settings, solar_curtail=True)
    for unit, scale, step in (("W", 1.0, 1), ("%", 8.0, 1), ("%", 8.0, 10)):
        for lag in (0, 45, 200):
            for loses in (0, 1):
                dev.update(limit=800.0, sent=[], now=0.0, sets=0, loses=loses)

                def show():
                    hass.states.async_set("number.pv", str(round(dev["limit"] / scale, 3)),
                                          {"min": 0, "max": 800 / scale, "step": step, "unit_of_measurement": unit})
                    hass.states.async_set("sensor.pv", str(solar()), {"unit_of_measurement": "W"})

                def set_value(call):
                    dev["sets"] += 1
                    w = call.data["value"] * scale
                    if w == 800 and dev["loses"]:            # a put-back its cloud accepts and forgets
                        dev["loses"] -= 1
                        return
                    dev["sent"].append((dev["now"] + lag, w))
                hass.services.async_register("number", "set_value", set_value)
                show()
                src = EntityMeterSource(hass, cfg)
                c.meters = [(cfg, src)]
                c._init_curtail({})
                low = []
                for t in range(0, 4 * 3600, 10):
                    dev["now"] = t
                    while dev["sent"] and dev["sent"][0][0] <= t:
                        dev["limit"] = dev["sent"].pop(0)[1]
                    show()
                    c._export_price_now = lambda rates, now: -0.05 if 3600 <= t < 3 * 3600 else 0.05
                    c.meter_readings = {"pv": await src.read()}
                    await c._curtail_solar(None, float(t), None)
                    if 2 * 3600 <= t < 3 * 3600:
                        low.append(dev["limit"])
                assert dev["limit"] == 800 and not c.curtail_held, (unit, step, lag, loses, dev, c.curtail_held)
                assert 100 <= min(low) and max(low) <= 230 and dev["sets"] <= 8, (unit, step, lag, loses, min(low), max(low), dev)
                # stopping while the lowered limit is not shown yet: put back all the same
                if lag:
                    dev["sent"].clear()
                    c._export_price_now = lambda rates, now: -0.05
                    for t in (20000.0, 20040.0):
                        await c._curtail_solar(None, t, None)
                    assert c.curtail_held and dev["sent"]
                    dev["loses"] = 0
                    await c.release_curtail()
                    assert dev["sent"][-1][1] == 800 and not c.curtail_held, dev
                    # ... and the next start does not take the lowered limit it still shows for the user's own
                    dev["limit"], dev["sent"] = 150.0, []
                    show()
                    c._curtail_sent.clear()
                    c.curtail_held["pv"] = curtail.Held(800.0, 150.0)
                    await c.release_curtail()
                    saved = json.loads(json.dumps(c.more_dump()))
                    assert saved["curtail_sent"] == {"pv": {"before": 150.0 if step != 10 else dev["limit"], "held": {"base": 800.0, "set_to": 150.0}}}, saved
                    dev["sent"].clear()
                    c._init_curtail(saved)
                    c._export_price_now = lambda rates, now: 0.05
                    for t in range(30000, 30400, 30):
                        await c._curtail_solar(None, float(t), None)
                    assert dev["sent"][-1][1] == 800 and not c.curtail_held, dev
                    c._init_curtail({"curtail_sent": {"pv": {"before": None}, "x": {"before": 100}}})
                    c._curtail_at = -1e18
                    await c._curtail_solar(None, 40000.0, None)
                    assert not c._curtail_sent                # (a damaged one, and a meter that is gone)
    # with a surplus load as well: it gets the solar, rather than the limit cutting it before the load has started (#839)
    dev.update(limit=800.0, sent=[], loses=0)
    lag, scale, unit, step, load = 0, 1.0, "W", 1, {"on": False}
    c._init_curtail({})
    c.settings = replace(c.settings, divert_entity="switch.i", divert_export_w=300, divert_min_soc=50)
    c.diverter = type(c.diverter)()
    c._export_price_now = lambda rates, now: -0.05
    hass.services.async_register("homeassistant", "turn_on", lambda call: load.__setitem__("on", True))
    c._curtail_grid = lambda: 150.0 + 600.0 * load["on"] - solar()
    for t in range(0, 1800, 10):
        dev["now"] = t
        while dev["sent"] and dev["sent"][0][0] <= t:
            dev["limit"] = dev["sent"].pop(0)[1]
        show()
        hass.states.async_set("switch.i", "on" if load["on"] else "off")
        await c._divert(float(t), {}, c._curtail_grid())
        await c._curtail_solar(None, float(t), None)
        await hass.async_block_till_done()
    assert load["on"] and dev["limit"] > 700, (load, dev)
    load["on"], c.diverter = False, type(c.diverter)()         # ... but a load that does not answer is not waited for
    hass.states.async_set("switch.i", "unavailable")
    for t in range(1800, 2400, 10):
        dev["now"] = t
        while dev["sent"] and dev["sent"][0][0] <= t:
            dev["limit"] = dev["sent"].pop(0)[1]
        show()
        await c._divert(float(t), {}, c._curtail_grid())
        await c._curtail_solar(None, float(t), None)
        await hass.async_block_till_done()
    assert not load["on"] and dev["limit"] == 150, (load, dev)
    c.meters, c.settings = [], replace(c.settings, solar_curtail=False, divert_entity="")
    print("limit    : the solar limit is back at the user's own, late, lost or in coarse steps")


async def main():
    h = await Home().start()
    await heating(h)
    await runs(h)
    await run_and_sun(h)
    await spare_solar(h)
    await diverter(h)
    await solar_limit(h)
    await h.stop()
    print("E2E switched loads OK")

asyncio.run(main())
