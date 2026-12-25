"""The loads HomePower switches (heating targets, appliance runs, the spare solar load) with devices that answer late, are
switched off by hand or are not there yet: days of minutes through the real coordinator, the end state checked (#831-#834)."""
from _home import Home
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from custom_components.homepower.core import appliance as ap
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

    def __init__(self, hass, ent, lag, loses=0):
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
            for loses in (0, 1):
                dev = Thermostat(hass, "climate.t", lag, loses)
                c.settings = replace(c.settings, heat_entities=(dev.ent,), heat_boost_c=3.0, heat_cut_c=2.0)
                c.heat_held.clear(), c._heat_skip.clear(), c._heat_sent.clear()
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
    c.appliances.clear()
    print("runs     : two with one switch last to the end of the later one")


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


async def main():
    h = await Home().start()
    await heating(h)
    await runs(h)
    await spare_solar(h)
    await h.stop()
    print("E2E switched loads OK")

asyncio.run(main())
