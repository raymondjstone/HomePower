"""A battery overdue a full charge charged to 100 % by itself (#1250), against real Home Assistant: off by default, whose turn it
is, its goal of its own or the user's taken to 100 %, emptied first where that is asked for, the last point to 100, one that
takes no more, the messages, and all of it kept over a restart."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile
from datetime import datetime, time, timedelta
from types import MappingProxyType, SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.core.models import Actual, Desired, Mode
from custom_components.homepower.core.rates import RateTable, Slot


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    hass.config_entries = SimpleNamespace(async_entries=lambda d=None: [entry], async_get_known_entry=lambda i: entry,
                                          async_update_entry=lambda e, options=None, **kw: object.__setattr__(
                                              e, "options", MappingProxyType(dict(options or {}))) or True)
    sent = []
    hass.services.async_register("notify", "phone", lambda c: sent.append(c.data["message"]))
    opts = {"price_peak": 30.0, "price_offpeak": 10.0, "offpeak_start": "23:30", "offpeak_end": "05:30", "notify_service": "notify.phone"}

    def save(**kw):
        opts.update(kw)
        coord.apply_settings(dict(opts))
    save()
    await mgr.save_device({"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "control_enabled": True,
                           "connection": {"host": "127.0.0.1", "port": port}}, new=True)
    await coord.async_refresh()
    now = dt_util.now()
    today = now.strftime("%Y-%m-%d")
    cal, st = coord.calibration, coord._snap.devices["a"]
    act = {"a": Actual(online=True, soc=50.0, power_w=0.0)}
    words = lambda: [e[2] for e in coord._snap.events]

    # ---- off by default, whatever is overdue
    coord.full_charge.first["a"], coord.full_charge.last = (now.date() - timedelta(days=20)).isoformat(), {}
    save(full_charge_days=14)
    coord._calibrate(now, act)
    assert cal.did is None and coord._full_world() == {} and coord._full_goal(now) is None and not coord._full_due("a", now)
    print("off      : nothing charged by itself")

    # ---- on: its turn, with a goal of its own up to the end of the cheap hours, through a whole cycle
    save(full_charge_now=True)
    await coord._async_update_data()
    assert cal.did == "a" and coord._full_world() == {"fill": "a", "refill": False} and coord._full_due("a", now), cal.dump()
    g = coord._full_goal(now)
    assert g.target_soc == 100 and g.by == time(5, 30) and g in coord._grid_goals(now)
    if not time(5) < now.time() < time(5, 30):                        # (in the last minutes of the cheap hours it waits for the next night)
        assert any(x.goal == "full charge" for x in coord.last_result.allocs), coord.last_result
    row = coord.extras_view(now, coord._rates())["full_charge"]["a"]
    assert row["phase"] == "charge" and row["overdue"], row
    json.dumps(coord.view()["advice"])
    await coord._advice_messages(now)
    assert any("charges it to 100% at its next charge" in m for m in sent), sent
    print("on       : its turn, with a goal of its own")

    # ---- a goal or a schedule of the user's charges it: that one goes to 100 % instead
    await mgr.save_goal({"id": "night", "target_soc": 90, "by": "05:30"})
    assert coord._full_goal(now) is None and len(coord._grid_goals(now)) == 1
    await mgr.delete_goal("night")
    await mgr.save_schedule({"id": "s", "start": "00:00", "end": "05:00", "mode": "charge", "power_w": 1000, "target_soc": 90})
    assert coord._full_goal(now) is None
    await mgr.delete_schedule("s")
    assert coord._full_goal(now) is not None
    real = coord._rates
    coord._rates = lambda: SimpleNamespace(offpeak_end=None)
    assert coord._full_goal(now).by == time(7)                        # no cheap hours to go by
    coord._rates = lambda: None
    assert coord._full_goal(now) is None                              # no prices to choose by
    coord._rates = real
    print("goals    : the user's own goal or schedule is used where there is one")

    # ---- paused, or a test run: nothing is sent, so nothing moves
    before = cal.dump()
    save(dry_run=True)
    coord._calibrate(now + timedelta(days=3), act)
    assert "while HomePower sends nothing" in coord._full_plan_words("a", today)
    assert "phase" not in coord.extras_view(now, coord._rates())["full_charge"]["a"]
    coord.adapters[0].config.extra["control_enabled"] = False         # monitor-only: it would not be charged anyway
    assert coord._full_plan_words("a", today) == "."
    coord.adapters[0].config.extra["control_enabled"] = True
    save(dry_run=False)
    assert cal.dump() == before
    # ---- full at 99 % by the reminder, but on its way to 100: it goes on; then full, once
    st.desired, st.decision, st.awaiting_confirm = Desired(Mode.CHARGE, 1000, target_soc=100), "sent", False
    coord.full_charge.last["a"] = today
    act["a"] = Actual(online=True, soc=99.0, power_w=10.0)
    coord._calibrate(now, act)
    assert cal.did == "a"
    for i in range(1, 125):                                           # and stays at 99: as full as it gets
        coord._calibrate(now + timedelta(minutes=i), act)
    assert cal.did is None and words()[-1].startswith("full:") and not cal.stopped, words()[-2:]
    print("full     : goes on from 99 to 100, and then back to normal")

    # ---- a big battery charged slowly: energy goes in, so it is not stuck
    coord.full_charge.last = {}
    act["a"] = Actual(online=True, soc=50.0, power_w=120.0)
    for i in range(200):
        coord._calibrate(now + timedelta(minutes=i), act)
    assert cal.did == "a" and not cal.stopped

    # ---- takes no more at 90 %: said once, with where to look; the reminder repeats it, and it is left for a week
    coord.full_charge.last = {}
    act["a"] = Actual(online=True, soc=90.0, power_w=0.0)
    for i in range(130):                                              # (up to now: run late in the evening, today stays today)
        coord._calibrate(now + timedelta(minutes=i - 129), act)
    await hass.async_block_till_done()
    assert cal.did is None and cal.stopped["a"][1] == 90 and "took no more at 90%" in words()[-1], words()[-2:]
    assert "charge limit in the battery's own app" in sent[-1], sent[-1]
    assert "tried again in a week" in coord._full_plan_words("a", today)
    assert coord.extras_view(now, coord._rates())["full_charge"]["a"]["stopped"] == 90
    print("stopped  :", sent[-1][:80])

    # ---- too few hours to fill it in three days: said so, and the others get their turn
    cal.stopped.clear()
    act["a"] = Actual(online=True, soc=60.0, power_w=0.0)
    coord._calibrate(now, act)
    cal.age = 72 * 3600.0
    coord._calibrate(now + timedelta(minutes=1), act)
    await hass.async_block_till_done()
    assert "no further than 60%" in sent[-1] and "no fuller than 60%" in words()[-1], (sent[-1], words()[-1])
    assert "more time" in coord._full_plan_words("a", today)
    assert coord.extras_view(now, coord._rates())["full_charge"]["a"]["short"] is True
    # ---- away with the batteries kept at rest: nothing moves
    cal.stopped.clear()
    save(away_rest_pct=60)
    mgr.away, long = True, coord._away_long
    coord._away_long = lambda now: True
    coord._calibrate(now, act)
    assert cal.did is None
    mgr.away, coord._away_long = False, long
    save(away_rest_pct=0)

    # ---- emptied first, where that is asked for
    cal.stopped.clear()
    save(full_charge_empty=True)
    coord._grid_last = None
    coord._calibrate(now, act)
    assert cal.phase == "charge"                                      # no grid reading to follow the house by: charged as it is
    cal.forget("a")
    coord._grid_last = (300.0, (1.0, 0.0, None))
    coord._calibrate(now, act)
    assert coord._full_world() == {"empty": "a"} and coord._full_goal(now) is None and "emptied into the house first" in words()[-1]
    assert coord.extras_view(now, coord._rates())["full_charge_empty"] is True
    pv = coord.preview_view()["segments"]["a"]
    assert {x["source"] for x in pv} == {"emptying"} and "discharge" in {x["mode"] for x in pv}, pv
    # #1264: with half-hourly prices it is held whenever the price is below the day's average, and the plan says so
    lo = dt_util.now().replace(minute=0, second=0, microsecond=0)
    slots = [Slot(lo + timedelta(minutes=30 * i), lo + timedelta(minutes=30 * i + 30), (0.10, 0.30)[i // 4 % 2]) for i in range(60)]
    coord._rates = lambda: RateTable(slots=slots)
    pv = coord.preview_view()["segments"]["a"]
    assert {x["mode"] for x in pv} == {"discharge", "hold"}, pv
    for x in pv:
        t = datetime.fromisoformat(x["start"]) + timedelta(seconds=1)
        assert (x["mode"] == "hold") is bool(coord._is_cheap(coord._rates(), t, coord._price_now(coord._rates(), t))), x
    ahead = coord.cheap_ahead(dt_util.now(), 40)                      # past the last price known, by the cheap hours typed in, if any
    assert ahead and max(b for _, b in ahead) <= slots[-1].end, ahead[-1]
    coord._rates = lambda: RateTable(offpeak_start=time(6, 30), offpeak_end=time(17, 15))      # hours off the half-hour, no prices
    ahead = coord.cheap_ahead(dt_util.now().replace(hour=1), 24)
    assert dt_util.as_local(max(b for _, b in ahead)).time() == time(17, 15), ahead[-1]
    coord._rates = lambda: None
    assert coord.cheap_ahead(dt_util.now(), 24) == []
    coord._rates = real
    again = HomePowerCoordinator(hass, entry, mgr, *mgr.build())      # a restart half way
    again._init_extras(json.loads(json.dumps(coord.extras_dump())))
    assert again.calibration.did == "a" and again.calibration.phase == "empty"
    # what it gives counts as following, however slowly; and its own reserve is as low as it goes
    st.desired, act["a"] = Desired(Mode.DISCHARGE, 200), Actual(online=True, soc=60.0, power_w=-200.0)
    for i in range(300):
        coord._calibrate(now + timedelta(minutes=i), act)
    assert cal.phase == "empty" and (coord.emptying_until()[1] - dt_util.utcnow()).total_seconds() < 44 * 3600
    kept = cal.dump()
    act["a"] = Actual(online=True, soc=20.0, power_w=-200.0)
    mgr.kept_back = lambda did: 20
    coord._calibrate(now + timedelta(minutes=300), act)
    assert cal.phase == "charge" and words()[-1].startswith("emptied at 20%"), words()[-1]
    del mgr.kept_back
    cal.phase, cal.emptied, cal.age = "empty", kept["emptied"], 0.0
    act["a"] = Actual(online=True, soc=1.0, power_w=-200.0)
    coord._calibrate(now + timedelta(minutes=1), act)
    assert coord._full_world() == {"fill": "a", "refill": True} and words()[-1].startswith("emptied at 1%"), words()[-1]
    act["a"] = Actual(online=True, soc=9.0, power_w=800.0)            # on its way back up to its minimum (10 %), once
    coord._calibrate(now + timedelta(minutes=2), act)
    assert coord._full_world()["refill"] is True
    act["a"] = Actual(online=True, soc=10.0, power_w=800.0)
    coord._calibrate(now + timedelta(minutes=3), act)
    act["a"] = Actual(online=True, soc=4.0, power_w=0.0)
    coord._calibrate(now + timedelta(minutes=4), act)
    assert coord._full_world() == {"fill": "a", "refill": False}, coord._full_world()
    cal.forget("a")
    act["a"] = Actual(online=True, soc=60.0, power_w=-200.0)
    st.desired = None
    coord._calibrate(now, act)
    cal.age = 48 * 3600.0
    coord._calibrate(now + timedelta(minutes=1), act)
    assert "not empty after two days (at 60%)" in words()[-1], words()[-1]
    print("emptied  : down to 1 %, or two days at most, then charged")

    # ---- switched off half way: nothing said of a full charge; and one that only reminds says so
    n = len(words())
    save(full_charge_now=False)
    coord._calibrate(now, act)
    assert cal.did is None and len(words()) == n and coord._full_plan_words("a", today) == "."
    save(full_charge_lift=True)
    assert "room kept for solar" in coord._full_plan_words("a", today)
    await coord.async_close()
    srv.close(); await srv.wait_closed()
    print("E2E FULL CHARGE OK")

asyncio.run(main())
