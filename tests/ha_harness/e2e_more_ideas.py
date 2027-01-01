"""More optional ideas (#285-#294) against real Home Assistant: each off by default and changing nothing, then switched on:
bad-data periods left out of a battery's figures, and the rest added as they are built."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower import websocket_api as H
from custom_components.homepower.core.rates import RateTable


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
    opts = {}

    def save(**kw):
        opts.update(kw)
        coord.apply_settings(dict(opts))
    installed = {"forecast_solar"}
    hass.config_entries = SimpleNamespace(async_get_known_entry=lambda i: entry, async_update_entry=lambda e, options=None, **kw: save(**(options or {})) or True,
                                          async_entries=lambda d=None: [entry] if d in (None, "homepower") else ([object()] if d in installed else []))
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    cmds = hass.data["websocket_api"]
    out, n = {}, [0]

    class Conn:
        user = SimpleNamespace(is_admin=True)
        def __init__(self): self.subscriptions = {}
        def send_result(self, i, result=None): out["r"] = ("ok", json.loads(json.dumps(result)))
        def send_error(self, i, code, msg): out["r"] = ("err", code, msg)
        def send_message(self, m): pass
        def async_handle_exception(self, msg, err): out["r"] = ("exc", repr(err))
    conn = Conn()

    async def call(type_, **kw):
        n[0] += 1
        msg = {"id": n[0], "type": type_, **kw}
        handler, schema = cmds[type_]
        out.pop("r", None)
        handler(hass, conn, msg if schema is False else schema(msg))
        for _ in range(300):
            if "r" in out: break
            await asyncio.sleep(0.05)
        return out.get("r")

    now = dt_util.now()
    flat = RateTable(peak=0.29, offpeak=0.13, offpeak_start=time(23, 30), offpeak_end=time(7, 30))

    # ---- no battery yet: the sized charge has no capacity to size
    save(sized_charge=True)
    assert coord.advice_view(now, flat)["sized"]["target_pct"] is None
    opts.clear(); coord.apply_settings({})


    r = await call("homepower/device/save", device={"device_id": "b1", "name": "A", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": port}})
    assert r[0] == "ok", r
    await coord.async_refresh()

    # ---- bad data (#285): off, nothing left out; a period by name, then the battery renamed: it follows the name
    assert coord.view()["bad_data"] is None and not coord.bad_data
    coord.health.weeks = {"2026-W47": {"b1": {"in": 10.0, "out": 6.0}}, "2026-W49": {"b1": {"in": 10.0, "out": 9.0}}}
    assert len(coord.health.efficiency("b1")) == 2
    r = await call("homepower/settings/save", settings={"bad_data": "nonsense"})
    assert r[0] == "err" and "line 1" in r[2], r
    save(bad_data="A: 2026-11-16 to 2026-11-22 # faulty\nghost: 2026-11-16 to 2026-11-22")
    v = coord.view()
    assert v["bad_data"]["unmatched"] == ["ghost"] and v["bad_data"]["periods"]["b1"][0]["note"] == "faulty", v["bad_data"]
    assert v["health"]["b1"]["left_out_weeks"] == 1 and coord.health.efficiency("b1") == [("2026-W49", 90.0)]
    assert coord.capacity.bad is coord.bad_data and coord.losses.bad is coord.bad_data
    a = coord.adapters[0]
    a.config.name = "Renamed"
    coord.set_config(coord.adapters, coord.schedules, coord.goals)
    assert not coord.bad_data and len(coord.health.efficiency("b1")) == 2
    save(bad_data="")
    assert coord.view()["bad_data"] is None
    print("bad data : ok")

    # ---- efficiency by power level (#287): recorded always, shown and used only when switched on
    assert "power_eff" not in coord.advice_view(now, None)
    for i in range(30):
        coord.power_eff.add("2026-12-01", "b1", 60.0 * i, 5.0 - 0.1 * i, -500, 0.0, 0.09)
        coord.power_eff.add("2026-12-01", "x2", 60.0 * i, 5.0 - 0.1 * i, -500, 0.0, 0.06)
    save(power_eff_report=True)
    v = coord.advice_view(now, None)
    assert v["power_eff"]["b1"]["discharge"][0] == 90.0 and v["power_eff_first"] is False, v
    real = coord.adapters
    two = [real[0], SimpleNamespace(config=SimpleNamespace(device_id="x2", name="X2", caps=real[0].config.caps, extra={}))]
    coord.adapters = two
    coord._house_now = lambda actuals: 800
    base = coord._wear_weights({})
    save(power_eff_first=True)
    w = coord._wear_weights({})
    assert w["b1"] == 1.0 and w["x2"] < 0.3 and w != base, (w, base)
    coord._house_now = lambda actuals: None             # house unknown: the usual sharing
    assert coord._wear_weights({}) == base
    coord._house_now = lambda actuals: 5000              # nothing measured at that power: the usual sharing
    assert coord._wear_weights({}) == base
    save(efficient_first=True)
    assert coord._wear_weights({}) == {"b1": 1.0, "x2": 1.0}      # (no round trips measured: no change)
    coord.adapters = real
    del coord._house_now
    save(power_eff_report=False, power_eff_first=False, efficient_first=False)
    await mgr.save_runtime()
    mgr2 = HomePowerManager(hass); await mgr2.async_load()
    assert mgr2.advice_data["power_eff"]["days"]["2026-12-01"]["b1"]
    print("power eff: ok")

    # ---- the usual use follows the temperature (#288): off, the learned use as it is; on, moved by the day's difference
    start = dt_util.now()
    coord.profile.expected_wh = lambda t, h, **_k: 8000.0
    coord.weather = {"day_delta_wh": 2400.0}
    assert coord._usage_wh(start, 12) == 8000.0
    save(temp_load=True)
    assert coord._usage_wh(start, 12) == 9200.0
    coord.weather = {}
    assert coord._usage_wh(start, 12) == 8000.0
    save(temp_load=False)
    del coord.profile.expected_wh
    print("temp load: ok")

    # ---- Pushover (#294) and more phone buttons (#289)
    import homeassistant.helpers.aiohttp_client as AC
    from custom_components.homepower import diagnostics as D
    from custom_components.homepower.core.pushover import MASK
    KEY = "k" * 30
    posted, replies = [], []

    class Resp:
        def __init__(self, status, body): self.status, self._body = status, body
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def json(self, content_type=None):
            if self._body == "bad": raise ValueError("not json")
            return self._body

    class Session:
        def post(self, url, data=None, timeout=None):
            posted.append((url, dict(data)))
            return Resp(*replies.pop(0))
        def get(self, url, timeout=None):
            posted.append((url, None))
            return Resp(200, {"sounds": {"siren": "Siren", "mine_1": "Mine"}})
    real_session = AC.async_get_clientsession
    AC.async_get_clientsession = lambda h: Session()
    sent_notify = []

    async def notify_po(call: ServiceCall):
        sent_notify.append(dict(call.data))
    hass.services.async_register("notify", "pushover_home", notify_po)
    phone = []

    async def notify_phone(call: ServiceCall):
        phone.append(dict(call.data))
    hass.services.async_register("notify", "mobile_app_x", notify_phone)

    # off: nothing to Pushover
    await coord._notify("offline:b1", "A is offline", True)
    assert not posted and not sent_notify and coord.view()["pushover_service"] is None and "siren" in coord.view()["pushover_sounds"]
    r = await call("homepower/pushover/test")
    assert r[0] == "err" and "nothing to send with" in r[2], r
    # the API with typed keys: masked in the panel, kept when sent back masked, blanked in a backup
    r = await call("homepower/settings/save", settings={"pushover_on": True, "pushover_user": KEY, "pushover_token": KEY,
                                                        "pushover_sound": "siren", "pushover_priority": "1", "pushover_device": "phone"})
    assert r[0] == "ok", r
    from types import MappingProxyType
    sync = lambda: object.__setattr__(entry, "options", MappingProxyType(dict(opts)))
    sync()
    assert H._settings(entry)["pushover_token"] == MASK and H._settings(entry, secrets=True)["pushover_token"] == KEY
    r = await call("homepower/settings/save", settings={"pushover_token": MASK, "pushover_user": MASK})
    assert r[0] == "ok" and opts["pushover_token"] == KEY and opts["pushover_user"] == KEY, (r, opts)
    sync()
    exp = (await call("homepower/export"))[1]
    assert exp["settings"]["pushover_token"] == "" and (await call("homepower/export", include_secrets=True))[1]["settings"]["pushover_token"] == KEY
    replies.append((200, {"status": 1}))
    await coord._notify("offline:b1", "A is offline", True)
    url, form = posted[-1]
    assert url.endswith("messages.json") and form["priority"] == "1" and form["sound"] == "siren" and form["device"] == "phone", form
    replies.append((200, {"status": 1}))
    await coord._notify("offline:b1", "A is offline", False)
    assert posted[-1][1]["priority"] == "-1" and posted[-1][1]["message"].startswith("Resolved")
    replies.append((400, {"status": 0, "errors": ["user identifier is invalid"]}))
    await coord._notify("offline:b1", "A is offline", True)
    assert coord._event_state.get("pushover_failed") == "Pushover" and coord._event_state.get("phone_failed") is None
    coord._often.raised = lambda key, message, now: message        # (the same alert many times over: not the limit of #855 here)
    # both failing (#296): each said once, in its own notice pointing at its own settings, not in turns at every alert
    notes = []
    SR = type(hass.services)
    real_pn = SR.async_call

    async def watch(self, domain, service, data=None, *a, **k):
        if domain == "persistent_notification":
            notes.append((service, dict(data or {})))
            return None
        if domain == "notify" and service == "missing_too":
            raise RuntimeError("Service notify.missing_too not found")
        return await real_pn(self, domain, service, data, *a, **k)
    SR.async_call = watch
    save(notify_service="notify.missing_too")
    coord._event_state.pop("pushover_failed", None)
    for _ in range(3):
        replies.append((400, {"status": 0, "errors": ["user identifier is invalid"]}))
        await coord._notify("offline:b1", "A is offline", True)
    made = [d for sv, d in notes if sv == "create" and d.get("notification_id") in ("homepower_phone_failed", "homepower_pushover_failed")]
    assert sorted(d["notification_id"] for d in made) == ["homepower_phone_failed", "homepower_pushover_failed"], notes
    po = next(d for d in made if d["notification_id"] == "homepower_pushover_failed")
    assert "Settings > Pushover" in po["message"] and "Also send alerts to" not in po["message"], po
    # Pushover works again: its notice goes, the notify service's stays
    replies.append((200, {"status": 1}))
    await coord._notify("offline:b1", "A is offline", True)
    assert ("dismiss", {"notification_id": "homepower_pushover_failed"}) in notes and coord._event_state.get("pushover_failed") is None
    assert ("dismiss", {"notification_id": "homepower_phone_failed"}) not in notes and coord._event_state.get("phone_failed") == "notify.missing_too"
    SR.async_call = real_pn
    coord._event_state.pop("phone_failed", None)
    # a notify entity, the newer kind (#1092): sent through notify.send_message; an unavailable one is said, as HA skips it silently
    from custom_components.homepower.coord_base import notify_exists
    got = []

    async def entity_send(call): got.append(dict(call.data))
    hass.services.async_register("notify", "send_message", entity_send)
    hass.states.async_set("notify.hall_ntfy", "unknown")
    assert notify_exists(hass, "notify.hall_ntfy") and not notify_exists(hass, "notify.nobody") and not notify_exists(hass, "notify")
    save(notify_service="notify.hall_ntfy", pushover_on=False)
    await coord._phone_send("offline:b1", "A is offline", True)
    assert got == [{"entity_id": "notify.hall_ntfy", "title": "HomePower", "message": "A is offline"}], got
    assert coord._event_state.get("phone_failed") is None
    hass.states.async_set("notify.hall_ntfy", "unavailable")
    await coord._phone_send("offline:b1", "A is offline", True)
    assert len(got) == 1 and coord._event_state.get("phone_failed") == "notify.hall_ntfy"
    hass.states.async_remove("notify.hall_ntfy")
    hass.services.async_remove("notify", "send_message")
    coord._event_state.pop("phone_failed", None)
    save(pushover_on=True)
    save(notify_service="")
    replies.append((400, {"status": 0, "errors": ["user identifier is invalid"]}))
    await coord._notify("offline:b1", "A is offline", True)
    assert coord._event_state.get("pushover_failed") == "Pushover"
    # a notify service that fails while Pushover works: Pushover's success leaves the notify service's notice
    save(notify_service="notify.missing_phone")
    replies.append((200, {"status": 1}))
    await coord._notify("offline:b1", "A is offline", True)
    assert coord._event_state.get("phone_failed") == "notify.missing_phone"
    save(notify_service="")                                     # no longer used: the next success takes its notice down
    replies.append((200, {"status": 1}))
    await coord._notify("offline:b1", "A is offline", True)
    assert coord._event_state.get("phone_failed") is None and coord._event_state.get("pushover_failed") is None
    replies.append((502, "bad"))
    r = await call("homepower/pushover/test")
    assert r[0] == "err" and "answered 502" in r[2], r
    real_post = Session.post
    Session.post = lambda self, url, data=None, timeout=None: (_ for _ in ()).throw(TimeoutError())
    r = await call("homepower/pushover/test")
    assert r[0] == "err" and r[2] == "no answer in time", r                 # said in the panel, not an internal error
    Session.post = real_post
    replies.append((200, {"status": 1}))
    assert (await call("homepower/pushover/test"))[1] == {"via": "api"}
    snd = (await call("homepower/pushover/sounds"))[1]
    assert snd["sounds"]["mine_1"] == "Mine" and snd["sounds"]["siren"] == "Siren" and snd["service"] is None
    Session.get = lambda self, url, timeout=None: (_ for _ in ()).throw(OSError("down"))
    assert "mine_1" not in (await call("homepower/pushover/sounds"))[1]["sounds"]
    # restore: a backup's blanked keys leave the saved ones
    res = await mgr.import_all({"homepower_export": 1, "settings": {"pushover_token": "", "pushover_user": MASK, "pushover_device": "tab"}}, entry)
    assert opts["pushover_token"] == KEY and opts["pushover_device"] == "tab", opts
    # diagnostics and the debug file leave the keys out
    assert KEY not in json.dumps(coord.debug_bundle(), default=str)
    assert "pushover_token" in D.REDACT
    # the integration installed: its notify service is used, the typed keys are not
    installed.add("pushover")
    n0 = len(posted)
    await coord._notify("offline:b1", "A is offline", True)
    assert len(posted) == n0 and sent_notify[-1] == {"title": "HomePower", "message": "A is offline", "data": {"priority": 1, "sound": "siren"},
                                                     "target": ["tab"]}, sent_notify
    assert (await call("homepower/pushover/test"))[1] == {"via": "notify.pushover_home"} and coord.view()["pushover_service"] == "notify.pushover_home"
    save(pushover_sound="", pushover_device="", notify_service="notify.pushover_home")      # already the notify service: not twice
    k = len(sent_notify)
    await coord._notify("offline:b1", "A is offline", True)
    assert len(sent_notify) == k + 1
    r = await call("homepower/pushover/test")
    assert r[0] == "err" and "already go to notify.pushover_home" in r[2], r
    save(notify_service="")
    await coord._notify("offline:b1", "A is offline", True)
    assert sent_notify[-1] == {"title": "HomePower", "message": "A is offline", "data": {"priority": 1}}
    installed.discard("pushover")
    hass.services.async_remove("notify", "pushover_home")
    assert coord.pushover_service() is None
    installed.add("pushover")
    assert coord.pushover_service() is None             # installed but no notify service yet
    installed.discard("pushover")
    AC.async_get_clientsession = real_session

    # more buttons (#289): off, the two; on, snooze / backup / hold first
    save(pushover_on=False, notify_service="notify.mobile_app_x")
    await coord._notify("offline:b1", "A is offline", True)
    assert [a["title"] for a in phone[-1]["data"]["actions"]] == ["Pause HomePower", "Hand back to Auto"]
    save(phone_actions=True)
    await coord._notify("offline:b1", "A is offline", True)
    acts = phone[-1]["data"]["actions"]
    assert [a["title"] for a in acts] == ["Snooze a day", "Backup now", "Hold 2 h", "Pause HomePower", "Hand back to Auto"], acts
    await coord._notify("nokey", "x", True)
    assert phone[-1]["data"]["actions"][0]["title"] == "Backup now"
    from homeassistant.core import Event
    await coord._on_action(Event("mobile_app_notification_action", {"action": acts[0]["action"]}))
    assert "offline:b1" in mgr.suppressed and mgr.suppressed["offline:b1"]["until"]
    await coord._on_action(Event("mobile_app_notification_action", {"action": "HOMEPOWER_BACKUP"}))
    assert mgr.backup
    await coord._on_action(Event("mobile_app_notification_action", {"action": "HOMEPOWER_HOLD"}))
    assert not coord.overrides          # the battery is monitor-only: nothing to hold (#407), said in the log
    assert any("hold did nothing" in str(e) for e in coord._snap.events), list(coord._snap.events)[-3:]
    ctl = coord.adapters[0].config.extra.get("control_enabled")
    coord.adapters[0].config.extra["control_enabled"] = True
    await coord._on_action(Event("mobile_app_notification_action", {"action": "HOMEPOWER_HOLD"}))
    assert coord.overrides and all(v[0].mode.value == "hold" for v in coord.overrides.values())
    assert any(e[2] == "every battery HomePower controls held for 2 hours from a notification button" for e in coord._snap.events)
    mgr.paused = True                    # nothing goes out then: said (#1244)
    await coord._on_action(Event("mobile_app_notification_action", {"action": "HOMEPOWER_HOLD"}))
    assert any("held for 2 hours" in e[2] and "nothing is sent to it" in e[2] for e in coord._snap.events), list(coord._snap.events)[-3:]
    mgr.paused = False
    coord.adapters[0].config.extra["control_enabled"] = ctl
    await coord._on_action(Event("mobile_app_notification_action", {"action": 5}))
    await coord._on_action(Event("mobile_app_notification_action", {"action": "SOMETHING_ELSE"}))
    await mgr.set_backup(False); coord.overrides.clear()
    save(phone_actions=False)
    await coord._on_action(Event("mobile_app_notification_action", {"action": "HOMEPOWER_BACKUP"}))
    assert not mgr.backup                                   # switched off: an old notification's button does nothing
    save(notify_service="")
    print("pushover : ok")

    # ---- the plan as a calendar (#290): not there while off
    from custom_components.homepower.calendar import PlanCalendar
    from custom_components.homepower import calendar as CAL
    added = []
    object.__setattr__(entry, "runtime_data", SimpleNamespace(coordinator=coord))
    await CAL.async_setup_entry(hass, entry, added.extend)
    assert added == []                                       # (made once its setting is on: e2e_devices.py, #1284)
    cal = PlanCalendar(coord, entry)
    assert not cal.available and cal.event is None
    assert await cal.async_get_events(hass, dt_util.now(), dt_util.now() + timedelta(days=2)) == []
    save(plan_calendar=True, price_peak=0.3, price_offpeak=0.1, offpeak_start="00:00", offpeak_end="23:59")
    coord._cal_cache = None
    await coord.async_refresh()
    assert cal.available
    evs = await cal.async_get_events(hass, dt_util.now() - timedelta(hours=1), dt_util.now() + timedelta(days=2))
    assert any(e.summary == "Cheap rate" for e in evs), evs
    assert cal.event is not None
    assert coord.plan_calendar() is coord._cal_cache[1]            # worked out at most once a minute
    real_preview = coord.preview_view
    coord.preview_view = lambda hours=24: 1 / 0
    coord._cal_cache = None
    assert coord.plan_calendar() == [] and cal.event is None
    coord.preview_view = real_preview
    # a half-hour that ends as the clocks go back ends at an earlier clock time: Home Assistant refused it, and all others with it (#1236)
    zone = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    from custom_components.homepower.core.plan_calendar import PlanEvent
    at = [datetime(2027, 10, 31, 0, m, tzinfo=timezone.utc) for m in (0, 30)] + [datetime(2027, 10, 31, 1, m, tzinfo=timezone.utc) for m in (0, 30)]
    kept, coord.plan_calendar = coord.plan_calendar, lambda: [PlanEvent(a, b, f"n{n}") for n, (a, b) in enumerate(zip(at, at[1:]))]
    evs = await cal.async_get_events(hass, at[0], at[-1])
    assert [(e.start.timestamp(), e.start.strftime("%H:%M"), e.end.strftime("%H:%M:%S")) for e in evs] == [
        (at[0].timestamp(), "01:00", "01:30:00"), (at[1].timestamp(), "01:30", "01:59:59"), (at[2].timestamp(), "01:00", "01:30:00")], evs
    coord.plan_calendar = kept
    dt_util.set_default_time_zone(zone)
    save(plan_calendar=False, price_peak=None, price_offpeak=None, offpeak_start="", offpeak_end="")
    print("calendar : ok")

    # ---- warranty (#291): off, nothing shown; a line by name, then the battery's own counter and HomePower's
    assert "warranty" not in coord.advice_view(now, None)
    r = await call("homepower/settings/save", settings={"warranty": "nonsense"})
    assert r[0] == "err" and "line 1" in r[2], r
    save(warranty="renamed: from 2026-01-01, 10 years, 6000 cycles" + chr(10) + "nobody: 5 MWh")
    coord.out_log.days = {"2026-11-01": {"b1": 100.0, "b1|hp": 0.0}}
    await coord.async_refresh()
    w = coord.advice_view(now, None)["warranty"]
    assert w["unmatched"] == ["nobody"] and [l["kind"] for l in w["batteries"]["b1"]["limits"]] == ["years", "cycles"], w
    assert w["batteries"]["b1"]["own_counter"] in (True, False) and any(k.startswith("b1") for k in coord.out_log.days[now.strftime("%Y-%m-%d")])
    act = coord.shown_actuals()["b1"]
    from dataclasses import replace as dc_replace
    assert coord._lifetime_out("b1", dc_replace(act, own_kwh=(10.0, 7.5))) == (7.5, True)
    assert coord._lifetime_out("b1", None)[1] is False
    save(warranty="")
    print("warranty : ok")

    # ---- voice (#292): on, the sentences written and the intents answer; off, both gone; someone else's file left alone
    from homeassistant.helpers import intent as I
    from custom_components.homepower import voice as V
    reloads = []

    async def conv_reload(call: ServiceCall):
        reloads.append(1)
    path = V._path(hass)
    assert not os.path.exists(path) and V.LEVEL not in {h.intent_type for h in I.async_get(hass)}
    save(voice=True)
    for _ in range(50):
        if os.path.exists(path): break
        await asyncio.sleep(0.02)
    assert os.path.exists(path), coord.voice_note
    assert open(path, encoding="utf-8").read().startswith(V.MARK) and coord.voice_note is None
    # the way people say them (#1325): Home Assistant's templates as regular expressions, its matcher not being installed here
    import re
    import yaml
    said = {kind: [re.compile(re.sub(r"\[([^\]]+)\] ?", r"(?:\1 )?", s), re.I) for d in x["data"] for s in d["sentences"]]
            for kind, x in yaml.safe_load(V.SENTENCES)["intents"].items()}
    for text, kind in (("what is the battery level", V.LEVEL), ("what's the battery level", V.LEVEL), ("whats the home battery level", V.LEVEL),
                       ("how full are the batteries", V.LEVEL), ("how long would the batteries last", V.RUNTIME),
                       ("how long will the battery last if the power goes down", V.RUNTIME), ("how long would the home battery last if the grid went down", V.RUNTIME),
                       ("how long can the batteries last in a power cut", V.RUNTIME), ("turn on backup mode", V.BACKUP), ("pause homepower", V.PAUSE)):
        assert [k for k, rs in said.items() if any(r.fullmatch(text) for r in rs)] == [kind], text
    assert {V.LEVEL, V.RUNTIME, V.BACKUP, V.PAUSE} <= {h.intent_type for h in I.async_get(hass)}
    said = lambda r: r.speech["plain"]["speech"]
    r = await I.async_handle(hass, "test", V.LEVEL, {})
    assert "percent" in said(r) or "cannot read" in said(r), said(r)
    r = await I.async_handle(hass, "test", V.RUNTIME, {})
    assert "last" in said(r), said(r)
    r = await I.async_handle(hass, "test", V.BACKUP, {"state": {"value": "on"}})
    assert said(r) == "Backup mode is on, but HomePower only monitors the battery, so the battery is not topped up." and mgr.backup      # (#1280)
    r = await I.async_handle(hass, "test", V.BACKUP, {"state": {"value": "off"}})
    assert said(r) == "Backup mode is off." and not mgr.backup
    r = await I.async_handle(hass, "test", V.PAUSE, {"state": {"value": "on"}})
    assert said(r) == "HomePower is paused." and mgr.paused
    # no state, or one that is neither on nor off, is refused: it is not "run again" (#1223)
    for slots in ({}, {"state": {"value": "ON"}}, {"state": {"value": None}}, {"state": {}}):
        try:
            await I.async_handle(hass, "test", V.PAUSE, slots)
            raise AssertionError(f"taken as off: {slots}")
        except I.InvalidSlotInfo:
            assert mgr.paused
    r = await I.async_handle(hass, "test", V.PAUSE, {"state": {"value": "off"}})
    assert said(r) == "HomePower is no longer paused, but it only monitors the battery: nothing is sent." and not mgr.paused
    # nothing is sent to the batteries: the answer says so (#1280)
    sends = coord.settings
    told = lambda: (V.reply(V.BACKUP, coord, "on"), V.reply(V.PAUSE, coord, "off"))
    mgr.paused = True
    was_on = {a.config.device_id: a.config.extra.get("control_enabled") for a in coord.adapters}
    for a in coord.adapters: a.config.extra["control_enabled"] = True
    assert told()[0].startswith("Backup mode is on, but HomePower is paused, so the batter"), told()
    mgr.paused = False
    coord.settings = dc_replace(coord.settings, dry_run=True)
    assert told()[0].startswith("Backup mode is on, but a test run is on, so") and told()[1] == "HomePower is no longer paused, but a test run is on: nothing is sent.", told()
    coord.settings = sends
    assert told() == ("Backup mode is on.", "HomePower is running again."), told()
    for a in coord.adapters: a.config.extra["control_enabled"] = False
    assert told()[1].startswith("HomePower is no longer paused, but it only monitors the batter"), told()
    for a in coord.adapters: a.config.extra["control_enabled"] = was_on[a.config.device_id]
    real_adapters, coord.adapters = coord.adapters, []
    assert told() == ("Backup mode is on.", "HomePower is running again."), told()
    coord.adapters = real_adapters
    # the replies when nothing is known
    real_comb, real_ready = coord._combined, coord.readiness
    coord._combined = lambda a: {"soc": None}
    coord.readiness = lambda: {"hours": 5.0, "capped": True, "basis": "usual use", "usable_kwh": 3.0}
    assert V.reply(V.LEVEL, coord) == "HomePower cannot read the batteries right now." and "more than 5" in V.reply(V.RUNTIME, coord)
    coord.readiness = lambda: {"hours": 1.0, "capped": False, "basis": "usual use", "usable_kwh": 1.0}      # (one, not "1 hours")
    assert V.reply(V.RUNTIME, coord) == "If the grid went down now, the battery would last about 1 hour at usual use, from 1 kilowatt hour, ignoring solar."
    coord.readiness = lambda: {"hours": 2.5, "capped": False, "basis": "usual use", "usable_kwh": 3.0}
    assert "about 2.5 hours at usual use, from 3 kilowatt hours" in V.reply(V.RUNTIME, coord)
    coord.readiness = lambda: {"hours": 2.5, "capped": False, "basis": "usual use", "usable_kwh": 3.0, "assumes_house": True}
    assert V.reply(V.RUNTIME, coord).endswith("ignoring solar, if they can power the house in a power cut."), V.reply(V.RUNTIME, coord)
    coord._combined = lambda a: {"soc": 64.4, "stored_kwh": 12.34}
    coord.readiness = lambda: None
    assert V.reply(V.LEVEL, coord) == "The batteries are at 64 percent, 12.3 kilowatt hours." and "does not know" in V.reply(V.RUNTIME, coord)
    coord._combined = lambda a: {"soc": 64.4, "stored_kwh": 12.34, "online": 1, "total": 2}      # one of two not reading (#545)
    assert V.reply(V.LEVEL, coord) == "The batteries are at 64 percent, 12.3 kilowatt hours; 1 battery is not reading."
    coord._combined = lambda a: {"soc": 64.4, "stored_kwh": 12.34, "online": 1, "total": 3}
    assert V.reply(V.LEVEL, coord).endswith("; 2 batteries are not reading.")
    coord._combined = lambda a: {"soc": 64.4, "stored_kwh": 12.34, "online": 1, "total": 1}      # one battery: said so
    assert V.reply(V.LEVEL, coord) == "The battery is at 64 percent, 12.3 kilowatt hours.", V.reply(V.LEVEL, coord)
    real_ad, coord.readiness = coord.adapters, (lambda: {"hours": 2.5, "capped": False, "basis": "usual use", "usable_kwh": 3.0})
    coord.adapters = coord.adapters * 2                                  # (one battery here; two say "batteries")
    assert V.reply(V.RUNTIME, coord).startswith("If the grid went down now, the batteries would last"), V.reply(V.RUNTIME, coord)
    coord.adapters = real_ad
    coord._combined, coord.readiness = real_comb, real_ready
    # switched off while a storm warning or a planned power cut keeps backup mode on: the reply says it stays on (#297)
    real_by = coord.backup_by
    coord.backup_by = lambda: "storm"
    assert V.reply(V.BACKUP, coord, "off") == "Backup mode stays on for a storm warning."
    coord.backup_by = lambda: "outage"
    assert V.reply(V.BACKUP, coord, "off") == "Backup mode stays on for a planned power cut."
    coord.backup_by = real_by
    hass.services.async_register("conversation", "reload", conv_reload)
    save(voice=False)
    for _ in range(50):
        if not os.path.exists(path): break
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.05)
    assert not os.path.exists(path) and reloads and V.LEVEL not in {h.intent_type for h in I.async_get(hass)}
    with open(path, "w", encoding="utf-8") as f:
        f.write("mine")
    await coord._apply_voice() if not coord.settings.voice else None
    save(voice=True)
    await asyncio.sleep(0.1)
    assert open(path, encoding="utf-8").read() == "mine" and "someone else's" in coord.voice_note, coord.voice_note
    assert coord.view()["voice_note"] == coord.voice_note
    save(voice=False)
    await asyncio.sleep(0.1)
    assert open(path, encoding="utf-8").read() == "mine"           # not ours: left
    os.remove(path)
    await V.async_apply(hass, coord, False)                         # nothing there: nothing to do
    real_write, real_remove = V._write, V._remove
    V._write = lambda p: 1 / 0
    assert await V.async_apply(hass, coord, True) == "voice commands could not be set up: division by zero"     # what went wrong (#550)
    V._write = real_write
    V.forget_intents(hass)
    # switched on, off and on again faster than a file is written: carried out in turn, and it ends as it is set (#1292)
    import time as _slow
    def slow_write(p):
        _slow.sleep(0.15)
        return real_write(p)
    V._write = slow_write
    for last in (False, True):
        for on in (True, False, True)[: 2 if not last else 3]:
            save(voice=on)
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.8)
        assert os.path.exists(path) is last and (V.LEVEL in {h.intent_type for h in I.async_get(hass)}) is last, (last, coord.voice_note)
        save(voice=False)
        await asyncio.sleep(0.3)
        assert not os.path.exists(path)
    V._write = real_write
    # HomePower deleted: its own sentences go and the agent reloads; someone else's file stays; a failure is only logged
    await V.async_apply(hass, coord, True)
    n_r = len(reloads)
    await V.remove_sentences(hass)
    assert not os.path.exists(path) and len(reloads) == n_r + 1
    await V.remove_sentences(hass)                     # nothing there: no reload
    assert len(reloads) == n_r + 1
    V._remove = lambda p: 1 / 0
    await V.remove_sentences(hass)
    V._remove = real_remove
    V.forget_intents(hass)
    assert V._Handler(coord, V.LEVEL).slot_schema is None and V._Handler(coord, V.PAUSE).slot_schema is not None
    from homeassistant.helpers import llm                       # offered to an AI assistant with what each is for (#1114)
    try:
        said = [llm.IntentTool(k, V._Handler(coord, k)).description for k in V.INTENTS]
        assert len(set(said)) == 4 and not any("Execute Home Assistant" in x for x in said), said
    except TypeError:                                            # (another release's arguments)
        assert all(V._Handler(coord, k).description for k in V.INTENTS)
    print("voice    : ok")

    # ---- planned power cuts from a calendar (#293): backup mode from the lead time until the cut ends
    asked = []

    async def get_events(call: ServiceCall):
        asked.append(dict(call.data))
        if call.data["entity_id"] == "calendar.broken":
            raise RuntimeError("no such calendar")
        if call.data["entity_id"] == "calendar.hung":
            await asyncio.sleep(3600)
        if call.data["entity_id"] == "calendar.away":
            return {}                                        # (Home Assistant leaves an unavailable entity out)
        t = dt_util.now()
        return {call.data["entity_id"]: {"events": [
            {"start": (t + timedelta(hours=3)).isoformat(), "end": (t + timedelta(hours=7)).isoformat(), "summary": "Planned work"}]}}
    hass.services.async_register("calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY)
    r = await call("homepower/settings/save", settings={"outage_calendar": "sensor.x"})
    assert r[0] == "err" and "calendar" in r[2], r
    r = await call("homepower/settings/save", settings={"outage_lead_h": 99})
    assert r[0] == "err", r
    assert not coord.backup_active and "outage" not in coord.advice_view(now, None)
    save(outage_calendar="calendar.cuts", outage_lead_h=2)
    assert coord._outage() is None                           # not read yet
    await coord._refresh_advice()
    o = coord.advice_view(now, None)["outage"]
    assert o["summary"] == "Planned work" and not o["active"] and not coord.backup_active, o
    save(outage_lead_h=6)
    assert coord._outage()["active"] and coord.backup_active and coord.backup_by() == "outage"
    assert coord.view()["backup_by"] == "outage"
    save(outage_calendar="calendar.broken")                  # another calendar: read at once; it fails, the cuts read are kept
    assert coord._advice_weather_at < 0
    await coord._refresh_advice()
    assert coord._advice_weather["outages_for"] == "calendar.cuts" and coord._outage() is None
    from custom_components.homepower import coord_base
    coord_base.ANSWER_S = 0.05
    save(outage_calendar="calendar.hung")                    # one that never answers: given up, not stuck until a restart (#813)
    await coord._refresh_advice()
    assert not coord._advice_busy and asked[-1]["entity_id"] == "calendar.hung" and coord._advice_weather["outages_for"] == "calendar.cuts"
    coord_base.ANSWER_S = 60
    save(outage_calendar="calendar.away")                    # an unavailable one: not "no cuts", and asked again in minutes (#851)
    coord._advice_weather.update(outages=[(now, now + timedelta(hours=2), "Cut")], outages_for="calendar.away")
    await coord._refresh_advice()
    assert coord._outage()["active"] and coord.backup_active
    n = len(asked)
    await coord._refresh_advice()
    assert len(asked) == n                                   # (not every cycle)
    coord._advice_weather_at -= 301
    await coord._refresh_advice()
    assert len(asked) == n + 1
    save(outage_calendar="", outage_lead_h=6)
    print("outages  : ok")

    srv.close()
    print("E2E more ideas OK")


asyncio.run(main())
