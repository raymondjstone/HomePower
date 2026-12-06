"""A battery's own lifetime counters: read, used for its weekly efficiency, and given up (back to HomePower's counting)
once it stops reporting them; counters that read zero are not counters."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.dirname(__file__)]

import asyncio
import conftest  # noqa: F401
import _harness  # noqa: F401
import _home
from custom_components.homepower import coord_accounting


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
