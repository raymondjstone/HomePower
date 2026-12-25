"""Grid, meters and circuits measured by energy counters: HomePower's energy is what they counted (#847, #848)."""
import asyncio
import math
import os
import random
import sys
import types
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.dirname(os.path.abspath(__file__))]
from _home import Home  # noqa: E402

from custom_components.homepower import coord_accounting as CA, coord_inputs as CI, meter_sources as MS  # noqa: E402
from custom_components.homepower.coord_sockets import socket_energy_key  # noqa: E402
from custom_components.homepower.core.meters import circuit_sockets, meter_energy_keys, meter_house_key  # noqa: E402
from custom_components.homepower.meter_sources import EntityMeterSource  # noqa: E402

T0 = datetime(2026, 6, 10, tzinfo=timezone.utc)
KWH = {"unit_of_measurement": "kWh"}


async def day(h, name, settings, meter=None, every=10, digits=2, gap=False):
    """24 hours of a house with solar; returns the true import and export."""
    c, hass, rng, clock = h.coord, h.hass, random.Random(2), {"t": 1e6}
    fake = types.SimpleNamespace(monotonic=lambda: clock["t"], time=lambda: clock["t"])
    CI._time = MS.time = CA.time = fake
    c.apply_settings({"grid_import_entity": "", "grid_export_entity": "", "grid_invert": False, "price_peak": 0.3, **settings})
    c.meters = [(meter, EntityMeterSource(hass, meter))] if meter else []
    c.set_circuits(circuit_sockets([meter]) if meter else [])
    c.meter.totals.clear()
    c.meter._last.clear()
    c._meter.forget("imp", "exp")
    use, true = 300, [0.0, 0.0, 0.0]
    for i in range(8640):
        clock["t"] += 10
        if rng.random() < 0.01:
            use = rng.choice([150, 200, 300, 900, 2500, 3200])
        hour = i / 360
        grid = use - (max(0.0, 3000 * math.sin((hour - 6) / 12 * math.pi)) if 6 < hour < 18 else 0.0)
        for n, w in enumerate((max(0.0, grid), max(0.0, -grid), use)):
            true[n] += w / 360_000
        off = gap and i // 360 % 5 == 4
        if i % (every // 10) == 0:
            for n, ent in enumerate(("sensor.imp", "sensor.exp", "sensor.use")):
                hass.states.async_set(ent, "unavailable" if off else f"{true[n] + 100:.{digits}f}", KWH)
        hass.states.async_set("sensor.watts", f"{grid:.0f}", {"unit_of_measurement": "W"})
        c.meter_readings = {meter["meter_id"]: await c.meters[0][1].read()} if meter else {}
        c._account(T0 + timedelta(seconds=10 * i), clock["t"], {}, c._grid_w({}), None)
    got = (c.meter.get("grid_in"), c.meter.get("grid_out"))
    print(f"{name:38}: import {got[0]:.2f} (true {true[0]:.2f}), export {got[1]:.2f} (true {true[1]:.2f})")
    return true, got


def near(got, true, most):
    return abs(got - true) <= most


async def main():
    h = await Home().start()
    real, c = (CI._time, MS.time, CA.time), h.coord
    try:
        both = {"grid_import_entity": "sensor.imp", "grid_export_entity": "sensor.exp"}
        for name, every, digits, most in (("steps of 0.01 kWh", 10, 2, 0.15), ("read every half hour", 1800, 3, 1.6)):      # (its last half hour not read yet)
            true, got = await day(h, name, both, every=every, digits=digits)
            assert near(got[0], true[0], most) and near(got[1], true[1], most), (name, got, true)
        true, got = await day(h, "the export counter alone, Reversed", {"grid_import_entity": "sensor.exp", "grid_invert": True})
        assert got[0] == 0 and near(got[1], true[1], 0.15), (got, true)

        meter = {"meter_id": "m", "name": "M", "kind": "entities", "channels": [
            {"key": "sensor.imp", "role": "grid", "entity": "sensor.imp"},
            {"key": "sensor.exp", "role": "grid", "entity": "sensor.exp", "invert": True},
            {"key": "sensor.use", "role": "house", "entity": "sensor.use"}]}
        true, got = await day(h, "a meter of counters", {}, meter)
        gkey = meter_energy_keys("m")[0]
        own = [c.meter.get(gkey + end) for end in ("_in", "_out")] + [c.meter.get(meter_house_key("m") + "_in")]
        assert all(near(a, b, 0.15) for a, b in zip((*got, *own), (*true[:2], *true))), (got, own, true)

        # out of reach one hour in five, with a power sensor to fall back on: nothing lost, nothing counted twice
        true, got = await day(h, "... with a power sensor behind it",
                              {"grid_import_entity": "sensor.watts", "grid_order": "meter,sensor,battery,glow,ihd,cloud"}, meter, gap=True)
        assert near(got[0], true[0], 0.3) and near(got[1], true[1], 0.3), (got, true)

        circuits = {"meter_id": "m", "name": "M", "kind": "entities", "channels": [
            {"key": "sensor.exp", "role": "solar", "entity": "sensor.exp"}, {"key": "sensor.use", "role": "circuit", "entity": "sensor.use"}]}
        true, _got = await day(h, "a solar counter and a circuit's", {}, circuits)
        use = c.meter.get(socket_energy_key(circuit_sockets([circuits])[0]["socket_id"]) + "_in")
        assert near(c.meter.get(meter_energy_keys("m")[1] + "_in"), true[1], 0.15) and near(use, true[2], 0.15), (c.meter.totals, true)

        # the picked sensors not read for a while, as another source was used: their next rise is not counted again
        c.apply_settings(both)
        c.meters = []
        h.hass.states.async_set("sensor.imp", "500", KWH)
        h.hass.states.async_set("sensor.exp", "500", KWH)
        c._grid_w({})
        CI._time = types.SimpleNamespace(monotonic=lambda: 1e8)
        h.hass.states.async_set("sensor.imp", "520", KWH)
        c._grid_w({})
        assert c._meter.take_kwh("imp") == 0.0
        CI._time = types.SimpleNamespace(monotonic=lambda: 1e8 + 600)
        h.hass.states.async_set("sensor.other", "523", KWH)                        # another counter picked: not a rise of 3 kWh
        c.apply_settings({**both, "grid_import_entity": "sensor.other"})
        c._grid_w({})
        assert c._meter.take_kwh("imp") == 0.0
    finally:
        CI._time, MS.time, CA.time = real
    await h.stop()
    print("E2E counters OK")


if __name__ == "__main__":
    asyncio.run(main())
