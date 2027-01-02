"""Ready for a power cut and through one, and the money features, against real Home Assistant: messages about the postcode's power cuts
(#1439), backup mode for a planned one or a weather warning (#1440), loads switched off without the grid and on again (#1443), the reminder
after a long one (#1444), free electricity sessions (#1442), the forecast's percentage learnt (#1445) and the money settings check (#1441)."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from homeassistant.core import CoreState
from homeassistant.helpers import aiohttp_client, storage
from homeassistant.util import dt as dt_util
from custom_components.homepower import coord_outage as CO, coord_powercuts as CP, websocket_api as W
from custom_components.homepower.const import POWERCUTS_KEY
from custom_components.homepower.core.meteoalarm import LINES_DOWN
from custom_components.homepower.core.models import Actual

HOME = "EH14 2BN"


class Resp:
    status = 200
    def __init__(self, body): self.body = body
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def read(self): return self.body
    content = property(_home.Body)


def work(ref="P1", hours=48, lasts=6, planned=True):
    """One cut as Northern Powergrid lists it, so many hours from now."""
    at = dt_util.utcnow() + timedelta(hours=hours)
    return {"Reference": ref, "Postcode": HOME, "NatureOfOutage": "Planned" if planned else "Unplanned", "LoggedTime": at.isoformat(),
            "EstimatedTimeTillResolution": (at + timedelta(hours=lasts)).isoformat()}


async def main():
    h = await _home.Home().start()
    hass, coord, mgr = h.hass, h.coord, h.mgr
    clock, mono, sent, lists = {"t": 1_800_000_000.0}, {"t": 10_000.0}, [], []
    CP._time = SimpleNamespace(time=lambda: clock["t"])
    hass.set_state(CoreState.running)

    class Session:
        def request(self, *a, **kw):
            got = lists.pop(0)
            if isinstance(got, Exception):
                raise got
            return Resp(json.dumps(got).encode())
    aiohttp_client.async_get_clientsession = lambda hass: Session()
    real_notify = coord._notify

    async def notify(key, text, raised):
        sent.append((key, text, raised))
        # by the time it goes out the file says so: a restart right after it does not tell again (#1455)
        kept = ((await storage.Store(hass, 1, POWERCUTS_KEY).async_load()) or {}).get("told", {})
        assert kept == json.loads(json.dumps(coord._pc_told)), (kept, coord._pc_told)
        await real_notify(key, text, raised)
    coord._notify = notify

    async def look(*rows):
        clock["t"] += 3600
        lists[:] = [list(rows)]
        sent.clear()
        await coord._refresh_powercuts()
        return list(sent)

    # ---- off: read, and not a word; on: told at once of what is listed, and once
    cfg = {"dno": "NPG", "dno_postcode": HOME}
    coord.apply_settings(cfg)
    assert await look(work()) == []
    cfg["dno_notify"] = True
    coord.apply_settings(cfg)
    hass.set_state(CoreState.starting)
    await coord._refresh_powercuts()
    assert sent == []                                                    # not while Home Assistant starts
    hass.set_state(CoreState.running)
    await coord._refresh_powercuts()
    (key, text, raised), = sent
    assert raised and text.startswith("Planned power cut for your postcode, from ") and HOME not in text
    assert await look(work()) == []
    got = await look(work(hours=72))
    assert got[0][0] == key and "Changed: starts" in got[0][1]
    clock["t"] += 3600
    lists[:] = [OSError("down")]
    sent.clear()
    await coord._refresh_powercuts()
    assert sent == [] and coord.powercuts_view()["error"]                # a failed look says nothing of the cut
    print("told      :", text)

    # ---- over a restart: not told again, on screen or on the phone (#1455); damage does no harm
    coord._init_powercuts()
    await coord._refresh_powercuts()
    assert sent == [] and list(coord._pc_told) == [key] and key not in coord._restored_sent, sent
    assert HOME not in json.dumps(list(coord._snap.events), default=str) and "Planned power cut listed" in json.dumps(list(coord._snap.events), default=str)
    got = await look()
    assert got[0][0] == key and not got[0][2] and "cancelled or moved" in got[0][1]

    # ---- another postcode, or switched off: taken down with nothing said
    # (and cut off just as it is noting what it tells, a reload: told all the same, and once: #1458)
    save = coord._pc_save

    async def slowly():
        await asyncio.sleep(0.05)
        await save()

    coord._pc_save = slowly
    clock["t"] += 3600
    lists[:] = [[work("F", hours=-1, planned=False)]]
    sent.clear()
    job = asyncio.create_task(coord._refresh_powercuts())
    while not coord._pc_told:
        await asyncio.sleep(0.001)
    job.cancel()
    assert (await asyncio.gather(job, return_exceptions=True))[0].__class__ is asyncio.CancelledError and not sent
    await hass.async_block_till_done()
    coord._pc_save = save
    got = list(sent)
    await coord._refresh_powercuts()
    assert sent == got and len(got) == 1, sent
    assert "Power cut listed for your postcode" in got[0][1]
    sent.clear()
    coord.apply_settings({**cfg, "dno_postcode": "EH14 2BP"})
    await coord._refresh_powercuts()
    assert [x[1:] for x in sent] == [("", False)]
    coord.apply_settings(cfg)
    sent.clear()
    await coord._refresh_powercuts()
    assert len(sent) == 1 and sent[0][2]
    coord.apply_settings({})
    sent.clear()
    await coord._refresh_powercuts()
    await coord._refresh_powercuts()
    assert [x[1:] for x in sent] == [("", False)] and "told" not in await storage.Store.async_load(coord._pc_store)
    print("taken down: another postcode, and switched off")

    # ---- backup mode for planned work of the postcode: only with the option, from the hours before it until it ends
    cfg = {"dno": "NPG", "dno_postcode": HOME, "outage_lead_h": 6}
    coord.apply_settings(cfg)
    await look(work(hours=5))
    assert coord.backup_by() is None and not coord.backup_active
    coord.apply_settings({**cfg, "dno": "SP", "dno_prepare": True})
    assert coord.backup_by() is None                                      # its list is not read yet
    coord.apply_settings({**cfg, "dno_prepare": True})
    assert coord.backup_by() == "outage" and coord.view()["advice"]["outage"]["active"]
    await look(work(hours=7))
    assert coord.backup_by() is None and not coord.view()["advice"]["outage"]["active"]
    await look(work(hours=-7))
    assert coord.backup_by() is None and coord.view()["advice"]["outage"] is None        # over
    await look(work(hours=-1, planned=False))
    assert coord.backup_by() is None                                      # a fault is too late to get ready for
    print("ready     : for planned work only")

    # ---- and for an orange or red warning that can bring lines down
    now = dt_util.utcnow()

    def warning(level=3, type_=1, onset=5, expires=9):
        at = lambda hrs: None if hrs is None else (now + timedelta(hours=hrs)).isoformat()      # noqa: E731
        coord._wx_mine = (("UK", 1.0, None), [{"level": level, "type": type_, "onset": at(onset), "expires": at(expires), "sent": at(-30)}])
        return coord.backup_by()
    coord.apply_settings({"warn_country": "UK", "outage_lead_h": 6})
    assert warning() is None
    coord.apply_settings({"warn_country": "UK", "outage_lead_h": 6, "warn_prepare": True})
    assert warning() == "warning" == warning(4) == warning(onset=-2) == warning(onset=-2, expires=None) == warning(onset=-2, type_=2) and coord.view()["backup_by"] == "warning"
    assert warning(2) is None and warning(onset=7) is None and warning(onset=-5, expires=-1) is None and warning(type_=5) is None and 5 not in LINES_DOWN
    assert warning(onset=None, expires=None) is None and warning(onset=-25, expires=None) is None      # no end given: for a day at most
    assert warning() == "warning"
    coord.apply_settings({"warn_country": "FR", "warn_prepare": True})
    assert coord.backup_by() is None                                      # another country's
    coord._wx_mine = None
    assert coord.backup_by() is None
    print("warnings  : orange and red, of the kinds that cut the power")

    # ---- without the grid: what is not needed goes off, and only that comes on again
    CO._time = SimpleNamespace(monotonic=lambda: mono["t"], time=lambda: clock["t"])
    calls, stuck = [], set()

    async def turn(call):
        ent, how = call.data["entity_id"], call.service[5:]
        ent = ent if isinstance(ent, str) else ent[0]
        calls.append((how, ent))
        if ent in stuck:
            raise OSError("no answer")
        hass.states.async_set(ent, how)
    for how in ("on", "off"):
        hass.services.async_register("homeassistant", f"turn_{how}", turn)
    for ent, state in (("switch.tv", "on"), ("switch.fan", "off"), ("switch.heater", "on"), ("switch.run", "on"), ("input_boolean.x", "on")):
        hass.states.async_set(ent, state)
    st = coord._snap.devices["a"]

    async def cycle(off_grid, secs=10, online=True):
        mono["t"] += secs
        st.actual = Actual(online=online, soc=60.0, power_w=-500.0, off_grid=off_grid)
        calls.clear()
        await coord._refresh_outage()
        return list(calls)
    shed = {"shed_entities": "switch.tv, switch.fan, switch.heater, switch.run, switch.gone"}
    await cycle(True)
    assert await cycle(True, 60) == []                                    # nothing chosen
    coord.apply_settings({**shed, "dry_run": True})
    assert await cycle(True, 60) == []
    coord.apply_settings(shed)
    await cycle(False)
    assert await cycle(True) == [] == await cycle(None) == await cycle(None, online=False)         # just seen; not read
    coord.run_has, had = (lambda e, but="": e == "switch.run"), coord.run_has
    stuck.add("switch.heater")
    assert await cycle(True) == [("off", "switch.tv"), ("off", "switch.heater"), ("off", "switch.run")]
    assert await cycle(True) == [("off", "switch.heater")]                # tried again
    stuck.clear()
    assert await cycle(True) == [("off", "switch.heater")] and await cycle(True) == []
    hass.states.async_set("switch.fan", "on")                             # switched on by hand meanwhile: left alone
    assert await cycle(True) == []
    assert json.loads(json.dumps(coord._event_state["shed"])) == {"off": ["switch.tv", "switch.heater"], "todo": []}
    coord._init_outage()                                                  # a restart in the middle of it
    assert await cycle(False) == [] == await cycle(False, 30)             # not at the first sign of the grid
    stuck.add("switch.tv")
    hass.states.async_set("switch.heater", "on")                          # put on by hand already
    assert await cycle(False, 40) == [("on", "switch.tv")]
    stuck.clear()
    assert await cycle(False) == [("on", "switch.tv")] and "shed" not in coord._event_state and await cycle(False) == []
    assert hass.states.get("switch.run").state == "off"                   # its appliance run's to switch
    await cycle(True)
    await cycle(True, 20)
    stuck.add("switch.tv")
    hass.states.async_set("switch.heater", "unavailable")
    await cycle(False)
    got = await cycle(False, 100)
    assert got == [("on", "switch.tv"), ("on", "switch.fan")] and coord._event_state["shed"]["off"] == ["switch.tv", "switch.heater"], got      # (the fan was on this time)
    await cycle(False, 600)
    assert "shed" not in coord._event_state                               # given up, and said in the log
    coord._event_state["shed"] = "damaged"
    assert await cycle(False, 100) == []
    coord.run_has = had
    coord._shed_busy = True
    assert await cycle(True, 100) == []
    coord._shed_busy = False
    coord._event_state.pop("shed")
    # the grid counts as down, or back, once it has been so for a little; as first read, at once (#1453)
    coord.apply_settings({})
    for first in (True, False):
        coord._init_outage()
        await cycle(first)
        assert coord._off_grid is first
    for secs, now_down, off in ((10, True, False), (14, True, False), (1, True, True), (9, False, True), (59, False, True), (1, False, False)):
        await cycle(now_down, secs)
        assert coord._off_grid is off, (secs, now_down)
    # one that will not go off is tried for ten minutes, no longer
    coord.apply_settings({"shed_entities": "switch.tv"})
    hass.states.async_set("switch.tv", "on")
    stuck.add("switch.tv")
    await cycle(True)
    assert await cycle(True, 20) == [("off", "switch.tv")] == await cycle(True, 570) and await cycle(True, 20) == []
    stuck.clear()
    coord._event_state.pop("shed")
    coord._init_outage()
    print("shed      : off without the grid, on again after it")

    # ---- nor does the cheap rate switch on or heat anything then (#1446)
    hass.states.async_set("switch.pool", "off")
    hass.states.async_set("water_heater.tank", "eco", {"temperature": 50.0, "min_temp": 30, "max_temp": 70})
    set_to = []

    async def heat(call):
        set_to.append(call.data["temperature"])
    hass.services.async_register("water_heater", "set_temperature", heat)
    coord.apply_settings({"divert_entity": "switch.pool", "divert_cheap": True, "heat_entities": "water_heater.tank", "heat_boost_c": 5})
    coord._cheap_now, acts = True, {"a": st.actual}
    for down in (True, False):
        await cycle(down)
        await cycle(not down, 5)                                          # (a moment the other way changes nothing, #1453)
        await cycle(down, 5)
        await cycle(down, 70)
        acts["a"] = st.actual
        for i in range(10):
            await coord._divert(clock["t"] + i * 600 + (0 if down else 9000), acts, 0.0)
            await coord._heat_storage(dt_util.now(), clock["t"] + i * 600 + (0 if down else 9000), None)
        assert bool(set_to) != down and (("on", "switch.pool") in calls) != down, (down, set_to, calls)
    coord.apply_settings({})
    print("cheap     : nothing switched on or heated off the batteries")

    # ---- the reminder after a long power cut: once, when the grid is back
    now = dt_util.now()
    coord.grid_events.events[:] = [{"did": "a", "name": "A", "start": (now - timedelta(hours=14)).isoformat(), "end": None, "soc_start": 90, "soc_end": None}]
    coord.apply_settings({})
    sent.clear()
    await cycle(False)
    coord.apply_settings({"outage_claim": True})
    await cycle(True)
    await cycle(False)
    assert sent == []                                                     # still open
    coord.grid_events.events[0]["end"] = (now - timedelta(minutes=5)).isoformat()
    await cycle(True)
    assert sent == []
    await cycle(False)
    await cycle(False)
    assert [(k, r) for k, _, r in sent] == [("event_claim", True)] and "13 h 55 min" in sent[0][1], sent
    print("claim     :", sent[0][1][:75])

    # ---- free electricity sessions: the charge during, the room before
    at = lambda hrs: (dt_util.utcnow() + timedelta(hours=hrs)).isoformat()      # noqa: E731
    assert coord.view()["free"] is None
    coord.apply_settings({"free_entity": "calendar.free"})
    assert coord.view()["free"] == {"on": False, "start": None, "end": None, "known": False}
    hass.states.async_set("calendar.free", "off", {"start_time": at(5), "end_time": at(6)})
    await coord.async_refresh()
    v = coord.view()
    assert v["free"]["known"] and v["free"]["start"] and not v["free"]["on"] and not coord.free_now
    assert any(x["source"] == "free electricity" for x in coord.preview_view(24)["segments"]["a"])
    acts = {"a": Actual(online=True, soc=60.0, power_w=0.0)}
    room = coord._free_room(dt_util.now(), acts, coord._rates(), 10)
    coord._sun_ahead = lambda now: lambda start, length: 1000.0          # sun to come before it: less is bought
    assert coord._free_room(dt_util.now(), acts, coord._rates(), 10)["a"] < room["a"]
    del coord._sun_ahead
    coord.apply_settings({"free_entity": "calendar.free", "import_limit_w": 900, "offpeak_start": "00:30", "offpeak_end": "05:30", "price_peak": 0.3, "price_offpeak": 0.07})
    less = coord._free_room(dt_util.now(), acts, coord._rates(), 10)
    assert 10 <= room["a"] < 97 and less.get("a", 100) > room["a"], (room, less)
    assert coord._free_room(dt_util.now(), {}, None, 10) == {}
    coord.adapters, keep = None, coord.adapters
    assert coord._free_room(dt_util.now(), acts, None, 10) == {}          # a failure holds nothing back
    coord.adapters = keep
    hass.states.async_set("calendar.free", "on", {"start_time": at(-0.5), "end_time": at(1)})
    await coord.async_refresh()
    assert coord.free_now and coord.view()["free"]["on"] and coord._free_room(dt_util.now(), acts, None, 10) == {}
    assert coord.last_result.reasons["a"] == "free electricity session", coord.last_result.reasons
    hass.states.async_set("calendar.free", "unavailable")
    await coord.async_refresh()
    assert coord.free_now                                                 # one that drops out is not over
    hass.states.async_set("calendar.free", "off")
    await coord.async_refresh()
    assert not coord.free_now
    print("free      : room before, charge during", room, less)

    # ---- the forecast's percentage, learnt
    today = dt_util.now().date()
    coord.apply_settings({"forecast_use_pct": 90})
    assert coord.forecast_pct() == 90 and coord.forecast_learnt() is None
    coord.apply_settings({"forecast_use_pct": 90, "forecast_learn": True})
    assert coord.forecast_pct() == 90 and coord.forecast_learnt()["pct"] is None
    mgr.pv_seen.add("a")
    for i in range(1, 20):
        day = (today - timedelta(days=i)).isoformat()
        coord.solar_log.note_total(day, 10.0)
        coord.daily.days[day] = {"pv": 7.0}
    assert coord.forecast_pct() == 70                                      # (not kept for the day while no solar was seen, #1448)
    for d in coord.daily.days.values():
        d["pv"] = 9.0
    assert coord.forecast_pct() == 70                                      # worked out once a day
    for i in range(1, 9):                                                  # a week the battery was faulty, marked as such: not counted
        coord.daily.days[(today - timedelta(days=i)).isoformat()]["pv"] = 2.0
    day = lambda n: (today - timedelta(days=n)).strftime("%d-%m-%Y")       # noqa: E731
    coord.apply_settings({"forecast_use_pct": 90, "forecast_learn": True, "bad_data": f"a: {day(8)} to {day(1)}"})          # (and at once)
    assert coord.forecast_pct() == 90 and coord.forecast_learnt()["days"] == 11
    for d in coord.daily.days.values():
        d["pv"] = 7.0
    coord._fc_learnt = None
    assert coord.forecast_pct() == 70 and coord._used_kwh(10.0) == 7.0 and coord.solar_comparison()["use_pct"] == 70
    print("learnt    : 70 %")

    # ---- what each money setting would save, asked for from the panel
    out = {}
    conn = SimpleNamespace(user=SimpleNamespace(is_admin=True), send_result=lambda i, res=None: out.update(r=("ok", res)), send_error=lambda i, c, m: out.update(r=(c, m)))
    hass.data.setdefault("websocket_api", {})
    W.async_register(hass)

    async def ask():
        handler, schema = hass.data["websocket_api"]["homepower/savings"]
        msg = {"id": 1, "type": "homepower/savings"}
        out.clear()
        handler(hass, conn, msg if schema is False else schema(msg))
        while "r" not in out:
            await asyncio.sleep(0.01)
        return out["r"]
    assert "switch on" in (await ask())[1]
    money = {"savings_check": True, "compare_tariffs": "Go; peak=0.30; cheap=0.08; window=00:30-05:30; export=0.15", "export_limit_w": 3000}
    coord.apply_settings(money)
    coord.usage.days = {}
    assert "at least 14 days" in (await ask())[1]
    coord.usage.days = {(today - timedelta(days=i)).isoformat(): {"imp": [0.3] * 48, "exp": [0.0] * 48, "load": [0.3] * 48, "pv": [0.0] * 48} for i in range(1, 31)}
    ok, got = await ask()
    assert ok == "ok" and got["days"] == 30 and got["tariff"] == "Go" and got["cheap_pct"] == 0 and got["rows"][0]["key"] == "cheap_pct" and got["rows"][0]["month"] > 1, got
    # with no tariff listed: at the prices HomePower goes by, typed or learnt from a price sensor (#1454)
    typed = {"savings_check": True, "price_peak": 0.30, "price_offpeak": 0.08, "offpeak_start": "00:30", "offpeak_end": "05:30", "export_price": 0.15, "export_limit_w": 3000}
    coord.apply_settings(typed)
    ok, same = await ask()
    assert ok == "ok" and same["tariff"] == "My tariff" and same["rows"] == got["rows"] and coord.whatif(30, {}, {})["tariff"] == "My tariff", same
    # ... as from an IHD: nothing typed, a sensor that gives the price now, and its two rates as Home Assistant recorded them
    hass.states.async_set("sensor.ihd_rate", "0.2886", {"unit_of_measurement": "GBP/kWh"})
    coord.apply_settings({"savings_check": True, "rates_entity": "sensor.ihd_rate"})
    at, to = [["23:30", "07:30"]], [["07:30", "23:30"]]
    coord.tariff_bands = {"entity": "sensor.ihd_rate", "known_slots": 48, "varies": False, "last_change": dt_util.utcnow().isoformat(),
                          "levels": [{"price": 0.1358, "windows": at, "hours": 8.0, "last_began": None}, {"price": 0.2886, "windows": to, "hours": 16.0, "last_began": None}]}
    assert coord._tariff_lines(coord._rates()).startswith("My tariff; peak=0.2886; cheap=0.1358; window=23:30-07:30\n"), coord._tariff_lines(coord._rates())
    ok, ihd = await ask()
    assert ok == "ok" and ihd["tariff"] == "My tariff" and ihd["rows"][0]["key"] == "cheap_pct" and ihd["rows"][0]["month"] > 1, ihd
    # ... and charged every night by a schedule in the battery's own app: that is how it is now, not 0 % (#1460)
    def app(custom, soc):
        slots = [{"start": "00:00", "end": "07:30", "mode": "charge", "power_w": 1000, "soc": soc}, {"start": "07:30", "end": "24:00", "mode": "idle", "power_w": 0, "soc": None}]
        return lambda: {"batteries": {"a": {"custom": custom, "week": [{"days": list(range(7)), "slots": slots}]}}}
    for view, custom, soc, now in (("anker_view", True, None, 100), ("ecoflow_app_view", True, 80, 80), ("anker_view", False, 100, 0)):
        setattr(coord.manager, view, app(custom, soc))
        ok, own = await ask()
        row = next(r for r in own["rows"] if r["key"] == "cheap_pct")
        assert ok == "ok" and own["cheap_pct"] == now and row["on"] == (now == 100) and row["month"] > 1, (view, own)
        delattr(coord.manager, view)
    # ... or by one HomePower cannot read: hardly anything was bought at the dear rate
    was = coord.usage.days
    coord.usage.days = {k: {**d, "imp": [0.9] * 15 + [0.0] * 32 + [0.9]} for k, d in was.items()}
    ok, own = await ask()
    assert own["cheap_pct"] >= 50 and next(r for r in own["rows"] if r["key"] == "cheap_pct")["on"], own
    coord.usage.days = was
    coord.tariff_bands = None
    coord.apply_settings({"savings_check": True})
    assert "does not know your prices yet" in (await ask())[1]
    coord.apply_settings(money)
    from custom_components.homepower.core.goals import Goal
    from datetime import time
    coord.goals = [Goal("g", frozenset(), 80, time(5, 30)), Goal("s", frozenset(), 100, time(5, 30), source="solar")]
    ok, got = await ask()
    assert got["cheap_pct"] == 80, got
    json.dumps(got)
    print("savings   :", got["rows"][0], got["best"])
    await h.stop()

asyncio.run(main())
