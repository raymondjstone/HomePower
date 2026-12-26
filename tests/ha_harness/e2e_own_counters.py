"""A battery's own lifetime counters: read, used for its weekly efficiency, and given up (back to HomePower's counting)
once it stops reporting them; counters that read zero are not counters."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.dirname(__file__)]

import asyncio
from datetime import timedelta
import conftest  # noqa: F401
import _harness  # noqa: F401
import _home
from custom_components.homepower import coord_accounting
from homeassistant.util import dt as dt_util


async def main():
    h = await _home.Home().start(batteries=("a",))
    coord, fake = h.coord, h.fakes["a"]
    drv = coord.adapters[0].driver

    async def cycle():
        drv._slow_at = 0                      # the extras (its own counters among them) are read this cycle
        await coord.async_refresh()

    fake.put(10262, 12345); fake.put(10264, 9876)
    await cycle(); await cycle()
    assert coord._snap.devices["a"].actual.own_kwh == (1234.5, 987.6)
    # they count at the cells (#341): the week stays on HomePower's AC-side counting while that sees everything...
    assert coord.health.base["a"]["own"] == 0.0, coord.health.base
    # ...and moves to them once HomePower's counting has been clearly short of them two days running
    coord.own_counters.gap = lambda did, today: "short"
    await cycle()
    assert coord.health.base["a"]["own"] == 1.0, coord.health.base        # its week runs on its own counters
    print("own      : read; the week runs on them only while HomePower's counting misses energy")
    del coord.own_counters.gap                                             # HomePower's counting catches up again...
    await cycle()
    assert coord.health.base["a"]["own"] == 0.0, "still reporting them: no waiting, back to HomePower's counting"
    coord.own_counters.gap = lambda did, today: "short"
    await cycle()
    assert coord.health.base["a"]["own"] == 1.0, coord.health.base

    # over a restart they stand as last kept until it reports them again: its cycles never fall to HomePower's own count (#695)
    from custom_components.homepower.coordinator import HomePowerCoordinator
    from custom_components.homepower.core.models import Actual
    from custom_components.homepower.sensor import Cycles
    h.mgr.own_check_data = coord.own_counters.dump()
    again = HomePowerCoordinator(h.hass, h.entry, h.mgr, *h.mgr.build())
    assert again._own_last["a"][0] == (1234.5, 987.6), again._own_last
    assert Cycles(again, h.entry, "a", "A", 10000).native_value == round(987.6 / again.adapters[0].config.caps.capacity_wh * 1000, 1)
    again.stop_listening()
    last_day = max(h.mgr.own_check_data["a"])
    older_day = (dt_util.now() - timedelta(days=3)).strftime("%Y-%m-%d")
    h.mgr.own_check_data = {"a": {older_day: h.mgr.own_check_data["a"][last_day]}}
    again = HomePowerCoordinator(h.hass, h.entry, h.mgr, *h.mgr.build())
    assert again._own_last["a"][0] == (1234.5, 987.6), again._own_last
    again.stop_listening()

    restored_own = again.own_counters
    restored_own.update(dt_util.now().strftime("%Y-%m-%d"), "a", None, (0.0, 0.0))
    h.mgr.own_check_data = restored_own.dump()
    again = HomePowerCoordinator(h.hass, h.entry, h.mgr, *h.mgr.build())
    assert "a" not in again._own_last, again._own_last
    again.stop_listening()
    # a battery that is offline for long has not stopped reporting them
    real_wait, coord_accounting.OWN_COUNTERS_WAIT_S = coord_accounting.OWN_COUNTERS_WAIT_S, 0.0
    real_read = coord.adapters[0].read

    async def gone():
        return Actual(online=False)
    coord.adapters[0].read = gone
    await cycle(); await asyncio.sleep(0.01); await cycle()
    assert coord._own_last["a"][0] == (1234.5, 987.6), coord._own_last
    coord.adapters[0].read, coord_accounting.OWN_COUNTERS_WAIT_S = real_read, real_wait
    await cycle()
    print("own      : kept over a restart, and while the battery is offline")

    fake.put(10262, 0); fake.put(10264, 0)                                 # it stops reporting them (zeros: not counters)
    await cycle()
    assert coord._snap.devices["a"].actual.own_kwh is None
    assert coord.health.base["a"]["own"] == 1.0, "a short gap: still waiting for them"
    coord_accounting.OWN_COUNTERS_WAIT_S = 0.0                             # (the hour's wait, shortened)
    await asyncio.sleep(0.01); await cycle()
    await asyncio.sleep(0.01); await cycle()
    assert coord.health.base["a"]["own"] == 0.0, coord.health.base        # given up: HomePower's counting from here
    print("own      : given up once it stops reporting them; HomePower's own counting again")
    await h.stop()
    print("E2E OWN COUNTERS OK")


asyncio.run(main())
