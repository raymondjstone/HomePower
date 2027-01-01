"""A battery that cannot be read now and then (#1022): its energy, the house's and the solar's are counted over each short dropout
as if it had been read, checked against the power that really flowed."""
import _home  # noqa: F401 - first: sets the import path

import asyncio
import random
import time
from dataclasses import replace

import custom_components.homepower.coordinator as coordinator
from custom_components.homepower.core.meters import MeterReading, meter_energy_keys
from custom_components.homepower.core.models import Actual
from homeassistant.util import dt as dt_util


async def main() -> None:
    h = await _home.Home().start(batteries=("a", "b"))
    coord, rng = h.coord, random.Random(1)
    coordinator.BRIEF_S = 0.0005
    real, real_wall, off, now_w, down = time.time, coord._wall, 0.0, {"a": -500.0, "b": -900.0}, False
    coord._wall = lambda mono=None: real_wall(mono) + off
    try:
        for a in coord.adapters:
            async def read(did=a.config.device_id):
                if did == "b" and down:
                    await asyncio.sleep(0.001)
                    return Actual(online=False)
                return Actual(online=True, soc=50.0, power_w=now_w[did], pv_w=300.0 if did == "b" else None, temp_c=20.0)
            a.read = read
        coord._grid_w = lambda *_a, **_k: 200.0
        coord.sockets = [{"socket_id": "s", "entity": "sensor.s", "parent": "b", "name": "S"}]             # 100 W on the port of the one that drops out
        coord.socket_readings = {"s": {"w": 100.0}}
        coord._read_sockets = lambda *_a, **_k: None
        await coord.async_refresh()
        keys = ("bat:a_out", "bat:b_out", "load_in", "pv_in", "pv_used_in", "ports_in")
        start, true, left, missed = {k: coord.meter.get(k) for k in keys}, dict.fromkeys(keys, 0.0), 0, 0
        for i in range(400):
            if left <= 0:
                down = not down and i < 390
                left = rng.choice((1, 2, 5)) if down else rng.randint(4, 30)
            left -= 1
            missed += down
            off += 10
            await coord.async_refresh()
            kwh = 10 / 3.6e6
            true["bat:a_out"] += 500 * kwh
            true["bat:b_out"] += 900 * kwh
            true["pv_in"] += 300 * kwh
            true["pv_used_in"] += 300 * kwh
            true["ports_in"] += 100 * kwh
            true["load_in"] += (200 + 500 + 900 + 300 - 100) * kwh
        got = {k: coord.meter.get(k) - start[k] for k in keys}
        assert missed > 25, missed
        for k in keys:
            assert abs(got[k] / true[k] - 1) < 0.005, (k, got[k], true[k], missed)
        # the grid and a smart meter missing a reading: counted across it; a grid stuck on an old value: not (#308)
        coord.meters = [({"meter_id": "m", "kind": "shelly", "name": "M", "channels": []}, None)]
        off += 1000

        async def cycle(grid, meter, age=None):
            nonlocal off
            off += 10
            coord._grid_w = lambda *_a, **_k: grid
            coord.grid_age_s = age
            coord.meter_readings = {"m": meter}
            await coord.async_refresh()
        coord._read_meters = lambda: asyncio.sleep(0)
        seen, kept = MeterReading(online=True, solar_w=700.0), MeterReading(online=True, solar_w=700.0, error="last reading kept: no reply")
        skey = meter_energy_keys("m")[1] + "_in"
        for gap, age, counted in ((None, None, True), (3000.0, 9999.0, False)):
            await cycle(200.0, seen)
            was = {k: coord.meter.get(k) for k in ("grid_in", skey)}
            for _ in range(4):
                await cycle(gap, kept, age)
            await cycle(200.0, seen)
            assert abs(coord.meter.get("grid_in") - was["grid_in"] - (200 * 50 / 3.6e6 if counted else 0)) < 2e-4, (gap, was)
            assert abs((coord.meter.get(skey) - was[skey]) / (700 * 50 / 3.6e6) - 1) < 0.02, coord.meter.totals
        # a command sent since the grid was read: the house is worked out from the readings that go with the grid's
        st = coord._snap.devices["a"]
        actuals = {did: s.actual for did, s in coord._snap.devices.items()}
        st.actual = replace(st.actual, power_w=3000.0)
        was, off = coord.meter.get("load_in"), off + 10
        coord._account(dt_util.now(), coord._wall(), actuals, 200.0, None)
        assert abs((coord.meter.get("load_in") - was) / (1800 * 10 / 3.6e6) - 1) < 0.05
        # what the batteries are steered by: a reading missing once or twice does not change it, one missing for longer does (#1185)
        worlds, real_compute, mono, ahead = [], coordinator.compute, time.monotonic, 0.0
        coordinator.compute = lambda w: worlds.append(w) or real_compute(w)
        time.monotonic = lambda: mono() + ahead
        try:
            def steered():
                w = worlds[-1]
                return None if w.grid_w is None else round(w.grid_w), {d.config.device_id: d.actual.power_w for d in w.devices}
            coord._grid_window = None
            await cycle(250.0, seen)
            assert steered() == (250, now_w), steered()
            for wait, grid in ((20, 250), (30, 250), (30, None)):
                ahead += wait
                await cycle(None, seen)
                assert steered()[0] == grid, (ahead, steered())
            await cycle(250.0, seen, age=290.0)
            ahead += 20
            await cycle(None, seen)
            assert steered()[0] is None, "a reading that was old already is not used for longer"
            full = dict(now_w)
            now_w["a"], ahead = None, ahead + 20
            await cycle(250.0, seen)
            assert steered()[1] == full, steered()
            assert coord._snap.devices["a"].actual.power_w is None, "shown as it was read"
            now_w.update(full)
        finally:
            coordinator.compute, time.monotonic = real_compute, mono
        # a battery removed: one added again within minutes under the same name counts nothing from before (#1026)
        assert "bat:a" in coord.meter._last and coord.meter.get("bat:a_out") > 0
        await h.mgr.delete_device("a")
        assert "bat:a" not in coord.meter._last and not coord.meter.get("bat:a_out")
    finally:
        coord._wall = real_wall
    # the clock an hour ahead and then put right (no network time at the start): what waits by it does not stand still (#1226)
    walls, real_curtail = [], coord._curtail_solar

    async def curtail(now, wall, rates):
        walls.append(wall)
    coord._curtail_solar = curtail
    try:
        for jump in (0, 3600, 0, -86400 * 365, 0):
            time.time = lambda j=jump: real() + j
            await coord._async_update_data()
    finally:
        time.time, coord._curtail_solar = real, real_curtail
    assert len(walls) == 5 and all(0 < b - a < 60 for a, b in zip(walls, walls[1:])) and abs(walls[-1] - real()) < 60, walls
    await h.stop()
    print("dropout energy: ok")


asyncio.run(main())
