"""tools/replay.py: a day recorded in a debug file plays through the real coordinator, and the saved decisions check
against a second run (the same inputs give the same decisions); a changed decision is reported."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "tools"), os.path.dirname(__file__)]

import asyncio, datetime as dtm, json
import conftest  # noqa: F401
import _harness  # noqa: F401
import _home
import replay as R


async def main():
    # a real debug file's shape: made by HomePower itself, with a few hours of readings logged
    h = await _home.Home().start(batteries=("a",))
    # a schedule that holds the battery from 22:30 to 22:45 (local time, as recorded)
    from homeassistant.util import dt as dt_util
    t0 = dtm.datetime(2026, 11, 30, 22, 0, tzinfo=dtm.timezone.utc)
    local = lambda m: dt_util.as_local(t0 + dtm.timedelta(minutes=m))
    await h.mgr.save_schedule({"id": "Evening hold", "device_ids": ["a"], "days": list(range(7)), "start": local(30).strftime("%H:%M"),
                               "end": local(45).strftime("%H:%M"), "mode": "hold", "priority": 5, "enabled": True})
    # options the settings object does not carry by name (a total charge limit), and some that must stay private
    opts = {**h.entry.options, "total_charge_limit_w": 1234, "notify_service": "notify.mobile_app_secret", "grid_entity": "sensor.my_meter",
            "load_rules": [{"entity": "switch.private_heater", "block": "discharge"}], "rates_entity": "sensor.private_rates"}
    object.__setattr__(h.entry, "options", opts) if hasattr(h.entry, "options") else None
    log = h.coord.reading_log
    log.rows.clear(); log._at = None                       # (the start-up refresh logged a row at the real time)
    for i in range(12):                                    # an hour of readings, every 5 minutes
        log.add((t0 + dtm.timedelta(minutes=5 * i)).isoformat(), 1e6 + 300 * i, 400.0 + 10 * i,
                {"a": (True, 60.0 - i, -800.0, 0.0, 400.0 + 10 * i)})
    debug = json.loads(json.dumps(h.coord.debug_bundle(), default=str))
    assert [s["id"] for s in debug["schedules"]] == ["Evening hold"], debug["schedules"]
    assert debug["options"].get("total_charge_limit_w") == 1234, debug["options"]
    flat = json.dumps(debug["options"])
    assert "secret" not in flat and "my_meter" not in flat and "private" not in flat, flat
    await h.stop()
    assert len(debug["readings_log"]["rows"]) == 12 and debug["battery_setup"]["a"]["capacity_wh"] > 0, debug.keys()
    assert debug["meter_delay_s"] == 0.0

    first = await R.replay(debug)
    assert len(first) == 12 and all("a" in r["decisions"] for r in first), first[:2]
    # the recorded grid reading is the one HomePower reads during the replay
    import replay as R2
    seen = []
    from custom_components.homepower import coordinator as C
    real_grid = C.HomePowerCoordinator._grid_w
    def spy(self, actuals):
        w = real_grid(self, actuals)
        seen.append((self.grid_source, w))
        return w
    C.HomePowerCoordinator._grid_w = spy
    try:
        await R2.replay(debug)
    finally:
        C.HomePowerCoordinator._grid_w = real_grid
    assert seen and all(src == "sensor.replay_grid" for src, _w in seen[-12:]) and seen[-1][1] == 510.0, seen[-3:]
    # an X1 has its recorded solar at every step: HomePower reads it from another register, and seldom (#1375)
    sunny = json.loads(json.dumps(debug)); sunny["battery_setup"]["a"]["kind"] = "anker_x1"; suns = []
    for i, r in enumerate(sunny["readings_log"]["rows"]):
        r["b"]["a"][3] = 100.0 * i
    def spy_sun(self, actuals):
        if "a" in actuals:
            suns.append(actuals["a"].pv_w)
        return real_grid(self, actuals)
    C.HomePowerCoordinator._grid_w = spy_sun
    try:
        await R2.replay(sunny)
    finally:
        C.HomePowerCoordinator._grid_w = real_grid
    assert list(dict.fromkeys(suns))[-12:] == [100.0 * i for i in range(12)], suns
    held = [r["t"][11:16] for r in first if r["decisions"]["a"].startswith("hold")]
    assert held and len(held) == 3, [(r["t"][11:16], r["decisions"]["a"][:40]) for r in first]
    again = await R.replay(debug)
    assert R.changes(first, again) == [], R.changes(first, again)
    print("replay   :", first[0]["decisions"]["a"][:70], "...", len(first), "steps, the same twice")
    edited = json.loads(json.dumps(first))
    edited[3]["decisions"]["a"] = "charge 9999 W: made up"
    diff = R.changes(edited, again)
    assert len(diff) == 1 and "made up" in diff[0], diff
    try:
        await R.replay({"readings_log": {"rows": []}})
        raise AssertionError("an empty file was accepted")
    except SystemExit as err:
        assert "no recorded readings" in str(err)
    print("E2E REPLAY OK")


asyncio.run(main())
