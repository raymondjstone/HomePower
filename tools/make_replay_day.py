"""Make the recorded days the replay check plays on every push (tests/replay_days), and the decisions they are held to.

    python tools/make_replay_day.py               # write the made-up winter day and its expected decisions
    python tools/make_replay_day.py --expected    # only redo the expected decisions (after a deliberate change)

A day of your own house works the same way: Diagnostics > Download debug file, save it as
tests/replay_days/<name>.debug.json, then run this with --expected to record what HomePower decides on it. Check the file
first: it holds no keys, serial numbers or addresses, but it does hold your house's readings for the day.
The made-up day: two batteries, a 23:30-05:30 cheap rate, a goal of 90% by 07:00, peak shaving at 3 kW, an evening of
heavy use and a little winter sun."""
from __future__ import annotations

import asyncio
import datetime as dtm
import json
import math
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "tests", "ha_harness"), os.path.dirname(__file__)]
DAYS = os.path.join(ROOT, "tests", "replay_days")
NAME = "winter-two-batteries"


async def make() -> dict:
    import conftest  # noqa: F401
    import _harness  # noqa: F401
    import _home

    h = await _home.Home().start(batteries=("garage", "loft"))
    try:
        await h.mgr.save_goal({"id": "Morning", "device_ids": [], "target_soc": 90, "by": "07:00", "max_power_w": 6000})
        opts = {**h.entry.options, "price_peak": 28.0, "price_offpeak": 7.0, "offpeak_start": "23:30", "offpeak_end": "05:30",
                "peak_shaving": True, "import_limit_w": 3000}
        object.__setattr__(h.entry, "options", opts)            # (the debug file takes them from the entry)
        h.coord.apply_settings(opts)
        log = h.coord.reading_log
        log.rows.clear()
        log._at = None
        t0 = dtm.datetime(2026, 12, 2, 12, 0, tzinfo=dtm.timezone.utc)
        soc = {"garage": 55.0, "loft": 40.0}
        for i in range(24 * 12):                                   # a day, every 5 minutes
            t = t0 + dtm.timedelta(minutes=5 * i)
            hour = t.hour + t.minute / 60
            house = 350 + (2600 if 17 <= hour < 20 else 0) + 400 * math.sin(i / 7) ** 2
            sun = max(0.0, 900 * math.sin((hour - 8.5) / 7 * math.pi)) if 8.5 <= hour < 15.5 else 0.0
            cheap = hour >= 23.5 or hour < 5.5
            charge = 2500.0 if cheap and soc["garage"] < 90 else 0.0
            out = 0.0 if cheap else min(house - sun, 2000.0) / 2 if house > sun else 0.0
            b = {}
            for did in soc:
                p = charge - out
                soc[did] = max(10.0, min(100.0, soc[did] + p * (5 / 60) / 10000 * 100))
                b[did] = (True, round(soc[did], 1), round(p), round(sun / 2) if did == "garage" else 0.0, None)
            grid = house - sun - sum(v[2] * -1 for v in b.values())
            log.add(t.isoformat(), 1e6 + 300 * i, round(grid), b)
        return json.loads(json.dumps(h.coord.debug_bundle(), default=str))
    finally:
        await h.stop()


def main() -> int:
    import replay as R
    os.makedirs(DAYS, exist_ok=True)
    path = os.path.join(DAYS, f"{NAME}.debug.json")
    if "--expected" not in sys.argv:
        debug = asyncio.run(make())
        with open(path, "w", encoding="utf8") as f:
            json.dump(debug, f, indent=1, sort_keys=True)
        print("wrote", path)
    for name in sorted(os.listdir(DAYS)):
        if name.endswith(".debug.json"):
            with open(os.path.join(DAYS, name), encoding="utf8") as f:
                run = asyncio.run(R.replay(json.load(f)))
            out = os.path.join(DAYS, name.replace(".debug.json", ".expected.json"))
            with open(out, "w", encoding="utf8") as f:
                json.dump(run, f, indent=1)
            print("wrote", out, len(run), "steps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
