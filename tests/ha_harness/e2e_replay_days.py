"""Every recorded day in tests/replay_days replays through the real control loop with the decisions it was saved with
(tools/make_replay_day.py --expected records them again after a deliberate change), and every decision stays within the
battery: never more power than it can take, never a discharge at or below its lowest charge, never a charge when full."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "tools"), os.path.dirname(__file__)]

import asyncio, json, re
import conftest  # noqa: F401
import _harness  # noqa: F401
import replay as R

DAYS = os.path.join(ROOT, "tests", "replay_days")
POWER = re.compile(r"^(charge|discharge) (\d+) W:")


def within(debug, run):
    """The decisions that break a battery's own limits, as text."""
    setup, rows = debug["battery_setup"], {r["t"]: r for r in debug["readings_log"]["rows"]}
    bad = []
    for step in run:
        row = rows.get(step["t"], {})
        for did, text in step["decisions"].items():
            m = POWER.match(text)
            if not m:
                continue
            mode, w = m.group(1), int(m.group(2))
            lim = setup[did]["max_charge_w" if mode == "charge" else "max_discharge_w"]
            soc = ((row.get("b") or {}).get(did) or [None, None])[1]
            if w > lim:
                bad.append(f"{step['t']} {did}: {mode} {w} W is over its {lim} W")
            if mode == "charge" and soc is not None and soc >= 100:
                bad.append(f"{step['t']} {did}: told to charge while full")
            if mode == "discharge" and soc is not None and soc <= setup[did].get("min_soc", 0):
                bad.append(f"{step['t']} {did}: told to discharge at {soc}%, its lowest charge")
    return bad


async def main():
    files = sorted(f for f in os.listdir(DAYS) if f.endswith(".debug.json"))
    assert files, "no recorded days"
    for name in files:
        with open(os.path.join(DAYS, name), encoding="utf8") as f:
            debug = json.load(f)
        with open(os.path.join(DAYS, name.replace(".debug.json", ".expected.json")), encoding="utf8") as f:
            expected = json.load(f)
        run = await R.replay(debug)
        diff = R.changes(expected, run)
        assert not diff, f"{name}: {len(diff)} decisions changed (run tools/make_replay_day.py --expected if meant):\n" + "\n".join(diff[:20])
        bad = within(debug, run)
        assert not bad, f"{name}:\n" + "\n".join(bad[:20])
        print(f"replay   : {name}: {len(run)} steps, the same decisions as saved, all within the batteries' limits")
    # the limits check itself catches a decision over a limit
    debug = {"battery_setup": {"a": {"max_charge_w": 100, "max_discharge_w": 100, "min_soc": 10}},
             "readings_log": {"rows": [{"t": "x", "b": {"a": [True, 100, 0, 0, None]}}, {"t": "y", "b": {"a": [True, 10, 0, 0, None]}}]}}
    bad = within(debug, [{"t": "x", "decisions": {"a": "charge 500 W: test"}}, {"t": "y", "decisions": {"a": "discharge 50 W: test"}},
                         {"t": "z", "decisions": {"a": "hold: test"}}])
    assert len(bad) == 3, bad
    print("E2E REPLAY DAYS OK")


asyncio.run(main())
