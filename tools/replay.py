"""Replay a real day through HomePower's control loop, from a debug file (Diagnostics > Download debug file).

    python tools/replay.py homepower-debug.json                       # what HomePower decides at each recorded step
    python tools/replay.py homepower-debug.json --save expected.json  # keep those decisions
    python tools/replay.py homepower-debug.json --check expected.json # decide again and report any step that changed

The debug file holds the last day of readings (every 5 minutes: the house's grid power, and each battery's charge, power,
solar and grid), each battery's limits and the settings. The replay runs the real coordinator against simulated batteries
fed those readings, on a clock set to each step's time, and records what it would tell each battery. Readings are played
as recorded (open loop: a simulated battery does not charge because it was told to), so it answers "given what really
happened, what does HomePower decide?", which is what a regression check needs. Needs Home Assistant installed, like the
checks in tests/ha_harness (python tools/test_ha.py sets that up).
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dtm
import json
import os
import sys
from typing import Any

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "tests", "ha_harness")]

ANKER = ("anker_e5000_pro", "anker_x1", "anker_solarbank_max_ac")


async def replay(debug: dict[str, Any]) -> list[dict[str, Any]]:
    """Each recorded step: its time and what HomePower decides for each battery ("mode [power W]: reason")."""
    import _harness  # noqa: F401 - Python 3.12+ server shutdown (tests/ha_harness/_harness.py)
    import _home
    from homeassistant.util import dt as dt_util

    log = debug.get("readings_log") or {}
    rows, setup = log.get("rows") or [], debug.get("battery_setup") or {}
    if not rows or not setup:
        raise SystemExit("this debug file has no recorded readings (it needs one from HomePower 0.3.16 or later)")
    ids = list(setup)
    clock: list[dtm.datetime] = [dtm.datetime.fromisoformat(rows[0]["t"])]
    real_now, real_utc = dt_util.now, dt_util.utcnow
    dt_util.now = lambda time_zone=None: clock[0].astimezone(time_zone) if time_zone else clock[0]     # type: ignore[assignment]
    dt_util.utcnow = lambda: clock[0].astimezone(dtm.timezone.utc)                                     # type: ignore[assignment]
    h = await _home.Home().start(batteries=tuple(ids))
    try:
        mgr, coord, hass = h.mgr, h.coord, h.hass
        for did, s in setup.items():          # the battery's own limits (simulated as an Anker battery of that size)
            dev = mgr.devices[did]
            await mgr.save_device({**dev, "kind": s.get("kind") if s.get("kind") in ANKER else "anker_e5000_pro",
                                   "capacity_wh": s.get("capacity_wh") or dev.get("capacity_wh"),
                                   "max_charge_w": s.get("max_charge_w") or dev.get("max_charge_w"),
                                   "max_discharge_w": s.get("max_discharge_w") or dev.get("max_discharge_w"),
                                   "min_soc": s.get("min_soc", 10), "grid_meter": s.get("grid_meter", "auto"),
                                   "solar": s.get("solar", "auto"), "control_enabled": bool(s.get("control_enabled", True))})
        for raw in debug.get("schedules") or []:      # the schedules and goals as they were
            try:
                await mgr.save_schedule(raw)
            except Exception as err:  # noqa: BLE001
                print("a schedule could not be loaded:", err, file=sys.stderr)
        for raw in debug.get("goals") or []:
            try:
                await mgr.save_goal(raw)
            except Exception as err:  # noqa: BLE001
                print("a goal could not be loaded:", err, file=sys.stderr)
        # the saved options as they were (files from before they were included: the settings, which are only part of them)
        settings = {k: v for k, v in (debug.get("options") or debug.get("settings") or {}).items() if v is not None}
        settings.update({"grid_import_entity": "sensor.replay_grid", "grid_order": "sensor,meter,battery,glow,cloud"})
        try:
            coord.apply_settings(settings)
        except Exception as err:  # noqa: BLE001 - a setting this version does not know: the rest still apply
            print("some settings could not be applied:", err, file=sys.stderr)
            coord.apply_settings({"grid_import_entity": "sensor.replay_grid", "grid_order": "sensor,meter,battery,glow,cloud"})
        if coord.settings.grid_entity != "sensor.replay_grid":      # the recorded grid reading must be the one HomePower reads
            raise SystemExit("the replay could not set its grid sensor (a setting this version names differently?)")
        for a in coord.adapters:            # an X1's solar: 10002 below, as while its own total (read every 15 real seconds) cannot be read (#1375)
            vars(a.driver).update(_pv_at=float("inf"), _pv_total_ok=None)
        out = []
        for row in rows:
            at = dtm.datetime.fromisoformat(row["t"])
            for level in coord._steady.levels.values():        # (its clock does not move here: the time between two steps has gone by)
                gone = (at - clock[0]).total_seconds()
                level.seen, level.back = level.seen - gone, None if level.back is None else level.back - gone
            clock[0] = at
            hass.states.async_set("sensor.replay_grid", "unknown" if row.get("grid_w") is None else str(row["grid_w"]),
                                  {"unit_of_measurement": "W"})
            for did, (online, soc, power, pv, grid) in (row.get("b") or {}).items():
                fake = h.fakes.get(did)
                if fake is None or not online:
                    continue                  # (an offline step keeps its last reading: the battery is read, not refused)
                if soc is not None:
                    fake.inp[10014] = int(round(soc))
                fake.put(10008, int(round(-(power or 0))))       # the register: negative = charging
                fake.put(10002, int(round(pv or 0)))
                fake.put(10012, int(round(grid or 0)))
            await coord.async_refresh()
            step: dict[str, str] = {}
            for did in ids:
                st = coord._snap.devices.get(did)
                d = st.desired if st else None
                step[did] = (f"{d.mode.value}{f' {d.power_w} W' if d and d.power_w else ''}: {st.reason}" if d and st
                             else f"no instruction: {(st.reason if st else '') or 'it runs itself'}")
            out.append({"t": row["t"], "decisions": step})
        return out
    finally:
        await h.stop()
        dt_util.now, dt_util.utcnow = real_now, real_utc        # type: ignore[assignment]


def changes(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[str]:
    """The steps whose decisions differ (by time and battery)."""
    before = {r["t"]: r["decisions"] for r in old}
    out = []
    for r in new:
        was = before.get(r["t"])
        if was is None:
            out.append(f"{r['t']}: not in the saved run")
            continue
        for did, now in r["decisions"].items():
            if was.get(did) != now:
                out.append(f"{r['t']} {did}: was \"{was.get(did)}\", now \"{now}\"")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("debug_file")
    ap.add_argument("--save", help="write the decisions to this file")
    ap.add_argument("--check", help="compare with decisions saved earlier; exit 1 if any step changed")
    args = ap.parse_args()
    with open(args.debug_file, encoding="utf8") as f:
        debug = json.load(f)
    run = asyncio.run(replay(debug))
    if args.save:
        with open(args.save, "w", encoding="utf8") as f:
            json.dump(run, f, indent=1)
        print(f"{len(run)} steps saved to {args.save}")
    if args.check:
        with open(args.check, encoding="utf8") as f:
            diff = changes(json.load(f), run)
        print("\n".join(diff) if diff else f"no change in {len(run)} steps")
        return 1 if diff else 0
    if not args.save:
        last: dict[str, str] = {}
        for r in run:                  # only when a battery's decision changes, to keep it readable
            for did, d in r["decisions"].items():
                if last.get(did) != d:
                    print(f"{r['t']}  {did}: {d}")
                    last[did] = d
    return 0


if __name__ == "__main__":
    sys.exit(main())
