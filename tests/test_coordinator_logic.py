"""The coordinator's own logic, tested without Home Assistant by stubbing the few HA names it imports."""
import asyncio
import sys
import types
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Generic, TypeVar

import pytest


def _stub_homeassistant():
    if "homeassistant" in sys.modules:
        return
    T = TypeVar("T")
    mods = {n: types.ModuleType(n) for n in ("homeassistant", "homeassistant.core", "homeassistant.helpers",
                                             "homeassistant.helpers.update_coordinator", "homeassistant.util", "homeassistant.util.dt")}
    mods["homeassistant.core"].HomeAssistant = object
    mods["homeassistant.core"].callback = lambda f: f

    class DataUpdateCoordinator(Generic[T]):
        def __init__(self, *a, **k):
            pass

    mods["homeassistant.helpers.update_coordinator"].DataUpdateCoordinator = DataUpdateCoordinator
    dt = mods["homeassistant.util.dt"]
    dt.now = lambda: datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    dt.UTC = timezone.utc
    dt.DEFAULT_TIME_ZONE = timezone.utc
    mods["homeassistant.util"].dt = dt
    sys.modules.update(mods)


_stub_homeassistant()
coordinator = pytest.importorskip("hp.coordinator")

from hp.core.anker_x1_map import X1_ALARMS  # noqa: E402
from hp.core.models import Actual, Capabilities, Desired, DeviceConfig, Mode  # noqa: E402
from hp.core.engine import DevIn, Settings, World  # noqa: E402
from hp.core.firmware import FirmwareLog  # noqa: E402
from hp.core.insights import PlanLog  # noqa: E402
from hp.core.pv_health import PvHealth  # noqa: E402
from hp.core.sanity import CommandBudget, RateLearner  # noqa: E402
from hp.core.traces import CommandTrace  # noqa: E402

Coord = coordinator.HomePowerCoordinator


class FakeManager:
    def __init__(self):
        self.confirmed, self.tests, self.paused, self.kept = set(), {}, False, {}

    def kept_back(self, device_id):
        return self.kept.get(device_id, 0)

    async def set_paused(self, on):
        self.paused = on


class FakeAdapter:
    def __init__(self, cfg, actual):
        self.config, self._actual, self.sent = cfg, actual, []

    async def apply(self, want):
        self.sent.append(want)

    async def read(self):
        return self._actual


def eco_cfg(power_control=False):
    caps = Capabilities(5000, 3000, 0, 10, frozenset({Mode.AUTO, Mode.HOLD, Mode.CHARGE}), power_control)
    return DeviceConfig("e", "Eco", "ecoflow", caps, extra={"control_enabled": True})


def bare(manager=None):
    c = Coord.__new__(Coord)
    c._epoch = 0.0
    c.manager = manager or FakeManager()
    c.rate_learner, c.traces, c.budget = RateLearner(), CommandTrace(), CommandBudget()
    c.plan_log, c.zero_seen = PlanLog(), coordinator.ZeroSeen()
    c.pv_health = PvHealth()
    c._snap = coordinator.Snapshot()
    c._read_fails, c._start_slow, c._slow_fail, c._reading, c._read_said = {}, set(), set(), {}, {}
    c.last_grid = 120.0
    c.last_result = types.SimpleNamespace(heating=set())
    c._log = lambda *a, **k: None
    c._set_release = lambda *a, **k: None
    c._rates = lambda: None
    c.settings = types.SimpleNamespace(dry_run=False, cooldown_s=120, rates_unit="main")
    from hp.core.sanity import HoldWatch
    c.hold_watch = HoldWatch(after_s=60)
    from hp.core.calibrate import Calibration
    c.calibration = Calibration()
    return c


def test_effective_config_uses_the_measured_rate_and_drops_charge_that_does_not_work():
    c = bare()
    cfg = eco_cfg()
    assert c._effective_config(cfg) is cfg
    c.rate_learner.rates["e"] = 2700
    assert c._effective_config(cfg).caps.max_charge_w == 2700
    for _ in range(3):
        c.traces.start("e", "charge", 0, "t", 40, 0)
        c.traces.observe("e", 700, 40, 0, "hold")                     # never charged
        c.traces.cancel("e")                                          # handed back until the next night
    got = c._effective_config(cfg).caps
    assert Mode.CHARGE not in got.supported_modes and Mode.HOLD in got.supported_modes
    c.traces.reset("e")
    assert Mode.CHARGE in c._effective_config(cfg).caps.supported_modes
    anker = eco_cfg(power_control=True)
    assert c._effective_config(anker) is anker                       # batteries with a power setpoint are left alone


def test_the_decision_log_marks_only_what_is_not_sent():
    """Why it did that (#1246): an order that waits, or is only planned, is marked; giving a battery back is sent whatever is off."""
    c = bare()
    c._retry_handback = set()
    c.manager.safe = False
    c.__class__ = type("Logs", (type(c),), {"paused": False})
    cfg, on = eco_cfg(), Actual(online=True, soc=40, power_w=0, mode=Mode.AUTO)
    a = FakeAdapter(cfg, on)
    st = coordinator.DeviceStatus(actual=on, reason="schedule x")

    def said(mode, act=on, **over):
        st.desired = None if mode is None else Desired(mode, 2000 if mode is Mode.CHARGE else None)
        kept = {k: getattr(c, k) for k in over}
        for k, v in over.items():
            setattr(c, k, v)
        try:
            return c._why_unsent(a, st, act)
        finally:
            for k, v in kept.items():
                setattr(c, k, v)
    dry = types.SimpleNamespace(dry_run=True)
    assert said(None) == "" and said(Mode.CHARGE) == "waiting"                              # its first command waits to be allowed
    assert said(Mode.CHARGE, Actual(online=True, soc=40, power_w=0, protected=True)) == "protected"
    c.manager.confirmed.add("e")
    assert said(Mode.CHARGE) == "" and said(Mode.CHARGE, paused=True) == "paused" and said(Mode.CHARGE, settings=dry) == "test_run"
    assert said(Mode.AUTO, settings=dry) == "" and said(Mode.AUTO, paused=True) == "paused"
    off = Actual(online=False)                                                              # nothing reaches it (#1274)
    assert said(Mode.CHARGE, off) == "offline" and said(Mode.CHARGE, off, paused=True) == "paused" and said(Mode.AUTO, off) == ""
    for _ in range(c.budget.limit):
        assert said(Mode.CHARGE) == "" and c.budget.allow("e", f"{coordinator.dt_util.now():%Y-%m-%d}", False)
    assert said(Mode.CHARGE) == "limit" and said(Mode.AUTO) == ""                           # today's commands are used up
    st.last_applied = Desired(Mode.CHARGE, 2000)
    assert said(Mode.CHARGE) == "" and said(Mode.HOLD) == "limit"                           # (the last of them is what it does)
    c.budget._n.clear()
    st.release_pending = True
    assert said(Mode.AUTO, off) == "offline"
    assert said(Mode.AUTO, paused=True) == "paused" and said(Mode.AUTO, paused=True, _retry_handback={"e"}) == ""
    cfg.extra["control_enabled"] = False
    assert said(Mode.AUTO) == "" and said(Mode.CHARGE) == "monitor_only"
    st.release_pending = False                                                              # (nothing to give back)
    assert said(Mode.AUTO) == "monitor_only"


def test_an_order_given_before_a_battery_went_offline_is_not_logged_again():
    """A battery that goes offline keeps the order it was given: only one it was never given is marked as not sent (#1274)."""
    c = bare()
    c._retry_handback, c.why, c._why_sig = set(), [], {}
    c.manager.safe = False
    c.manager.confirmed.add("e")
    c.__class__ = type("Logs", (type(c),), {"paused": False})
    c._price_now = lambda *a: None
    a, on, off = FakeAdapter(eco_cfg(), Actual(online=True, soc=40, power_w=0)), Actual(online=True, soc=40, power_w=0), Actual(online=False)
    world = types.SimpleNamespace(rates=None, cheap_now=False, backup_active=False, away=False, forecast_kwh=None, reserve_floor_pct=0, solar_ceiling={})
    st = coordinator.DeviceStatus(desired=Desired(Mode.CHARGE, 2000), reason="schedule x")
    note = lambda act: c._note_decision(a, st, act, world, types.SimpleNamespace(notes=[]), None, coordinator.dt_util.now())
    note(on), note(off), note(on)
    assert [w["unsent"] for w in c.why] == [""]
    note(off)
    st.desired, st.reason = Desired(Mode.HOLD), "schedule y"                     # a new one, that it never got
    note(off), note(off)
    assert [w["unsent"] for w in c.why] == ["", "offline"]
    note(on)                                                                    # it answers again: told now
    assert [w["unsent"] for w in c.why] == ["", "offline", ""]


def test_the_first_command_to_an_unproven_battery_waits_for_the_user():
    async def go():
        c = bare()
        cfg = eco_cfg()
        a = FakeAdapter(cfg, Actual(online=True, soc=40, power_w=0, mode=Mode.CHARGE))
        st = coordinator.DeviceStatus(actual=a._actual, reason="schedule x")
        want = Desired(Mode.CHARGE, 2000, target_soc=80)
        await c._apply_and_verify(a, st, want, [])
        assert a.sent == [] and st.awaiting_confirm and st.last_error is None      # nothing sent, and not reported as a failure
        c.manager.confirmed.add("e")
        await c._apply_and_verify(a, st, want, [])
        assert a.sent == [want] and not st.awaiting_confirm
        assert st.last_command["why"] == "schedule x" and st.last_command["soc"] == 40   # the inputs behind it are kept
        assert "e" in c.traces._open                                                     # and its effect is being watched
    asyncio.run(go())


def test_proven_battery_needs_no_confirmation_and_handback_is_never_held_up():
    async def go():
        c = bare()
        c.manager.tests["e"] = {"ok": True}
        a = FakeAdapter(eco_cfg(), Actual(online=True, soc=40, power_w=0, mode=Mode.AUTO))
        st = coordinator.DeviceStatus(actual=a._actual)
        await c._apply_and_verify(a, st, Desired(Mode.HOLD), [])
        await c._apply_and_verify(a, st, Desired(Mode.AUTO), [])
        assert [w.mode for w in a.sent] == [Mode.HOLD, Mode.AUTO]
    asyncio.run(go())


def test_phone_notification_buttons_pause_and_hand_back():
    async def go():
        c = bare()
        forced = []

        async def release_all(force=False):
            forced.append(force)
        c.release_all = release_all
        await c._on_action(types.SimpleNamespace(data={"action": coordinator.ACTION_PAUSE}))
        assert c.manager.paused
        c.manager.paused = False
        await c._on_action(types.SimpleNamespace(data={"action": coordinator.ACTION_HAND_BACK}))
        assert c.manager.paused                                       # handed back, and stays that way
        assert forced == [True]                                       # even if HomePower was already paused
        await c._on_action(types.SimpleNamespace(data={"action": "SOMETHING_ELSE"}))   # ignored
    asyncio.run(go())


def test_plan_is_recorded_for_the_chart():
    c = bare()
    c.adapters = []
    from hp.core.reconcile import Decision
    st = coordinator.DeviceStatus(desired=Desired(Mode.CHARGE, 1500))
    st.decision = Decision.OK                                     # it was told (sent, or already doing it)
    c._snap.devices["e"] = st
    watched = coordinator.DeviceStatus(desired=Desired(Mode.CHARGE, 1500))    # monitor-only / paused: decision None, sent nothing
    c._snap.devices["m"] = watched
    now = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    c._record_plan(now, {"e": Actual(online=True, power_w=1400), "m": Actual(online=True, power_w=0)})
    st.desired = Desired(Mode.AUTO)
    c._record_plan(now.replace(minute=30), {"e": Actual(online=True, power_w=-200)})
    rows = {r[0][11:16]: r[1:] for r in c.plan_log.view("e", now.replace(minute=40))["rows"]}
    assert rows["12:00"] == [1500, 1400] and rows["12:30"] == [None, -200]
    mrows = {r[0][11:16]: r[1:] for r in c.plan_log.view("m", now.replace(minute=40))["rows"]}
    assert mrows["12:00"] == [None, 0]                            # not scored against a plan it never got
    st.desired, st.decision = Desired(Mode.CHARGE, 1500), Decision.SKIP_PROTECTED      # its own protection, or a power cut: sent nothing (#1232)
    c._record_plan(now.replace(hour=11), {"e": Actual(online=True, power_w=-900, protected=True)})
    assert c.plan_log.view("e", now.replace(hour=11))["rows"][-1][1:] == [None, -900]
    st.decision, c.settings = Decision.APPLY, types.SimpleNamespace(dry_run=True)       # a test run only says what it would send (#1237)
    c._record_plan(now.replace(hour=9), {"e": Actual(online=True, power_w=-800)})
    c.settings, st.awaiting_confirm = types.SimpleNamespace(dry_run=False), True         # nor is it sent before the user allows the first command
    c._record_plan(now.replace(hour=10), {"e": Actual(online=True, power_w=-700)})
    st.awaiting_confirm = False
    assert [c.plan_log.view("e", now.replace(hour=h))["rows"][-1][1:] for h in (9, 10)] == [[None, -800], [None, -700]]
    st.decision = Decision.OK
    st.desired = Desired(Mode.HOLD)
    c.adapters = [types.SimpleNamespace(config=types.SimpleNamespace(device_id="e", caps=types.SimpleNamespace(power_control=False)))]
    c._record_plan(now.replace(hour=13), {"e": Actual(online=True, power_w=300)})     # Held through its reserve: its panels charge it
    c.adapters = [types.SimpleNamespace(config=types.SimpleNamespace(device_id="e", caps=types.SimpleNamespace(power_control=True)))]
    c._record_plan(now.replace(hour=13, minute=30), {"e": Actual(online=True, power_w=300)})   # an Anker's Hold stops that: not following
    rows = {r[0][11:16]: r[1:] for r in c.plan_log.view("e", now.replace(hour=13, minute=40))["rows"]}
    assert rows["13:00"] == [300, 300] and rows["13:30"] == [0, 300]
    # no power named (#712): as fast as it can, at the rate it was seen to charge at where that is known
    c.adapters = [types.SimpleNamespace(config=types.SimpleNamespace(device_id="e", caps=Capabilities(5000, 2300, 2000)))]
    for minute, mode, rates, want in ((0, Mode.CHARGE, {}, 2300), (30, Mode.DISCHARGE, {}, -2000), (60, Mode.CHARGE, {"e": 1800}, 1800)):
        c.rate_learner = RateLearner(rates)
        st.desired = Desired(mode)
        t = now.replace(hour=14) + timedelta(minutes=minute)
        c._record_plan(t, {"e": Actual(online=True, power_w=100)})
        assert c.plan_log.view("e", t)["rows"][-1][1] == want, (mode, rates)


def test_tariff_drift_alerts_only_when_the_history_disagrees_for_long_enough():
    from hp.core.alerts import AlertTracker
    from datetime import time as _t
    sent = []

    async def go():
        c = bare()
        c.alerts = AlertTracker()
        c.settings = types.SimpleNamespace(offpeak_start=_t(23, 30), offpeak_end=_t(7, 30))
        c._tariff = types.SimpleNamespace(start=_t(0, 30), end=_t(5, 30), days=6)

        async def notify(key, msg, raised):
            sent.append((key, raised))
        c._notify = notify
        await c._check_tariff_drift(0)
        assert sent == []                                                # just noticed: wait
        await c._check_tariff_drift(7 * 3600)
        assert sent == [("tariffdrift", True)]
        c._tariff = types.SimpleNamespace(start=_t(23, 30), end=_t(7, 30), days=6)
        await c._check_tariff_drift(8 * 3600)
        assert sent[-1] == ("tariffdrift", False)                        # resolved when it matches again
    asyncio.run(go())


def test_startup_note_says_what_was_restored_and_what_is_unreachable():
    c = bare()
    c.manager.ecoflow_orig, c.manager.forced = {"e": {}}, set()
    c.rate_learner.rates["e"] = 2800
    c.adapters = [FakeAdapter(eco_cfg(), None)]
    c._startup_check({"e": Actual(online=False)})
    assert "1 saved hand-back setting," in c.startup_note and "Could not reach: Eco" in c.startup_note
    c._startup_follow({"e": Actual(online=False)})
    assert "Could not reach: Eco" in c.startup_note and "since" not in c.startup_note
    c._startup_follow({"e": Actual(online=True, soc=50)})                  # it answers a moment later: said, no longer unreachable
    assert "Could not reach" not in c.startup_note and c.startup_note.endswith("Eco did not answer at the start but has since.")


def test_release_all_when_paused_only_with_force():
    async def go():
        c = bare()
        c.manager.paused = True
        a = FakeAdapter(eco_cfg(), Actual(online=True, soc=40))
        c.adapters = [a]
        c._snap.devices["e"] = coordinator.DeviceStatus(release_pending=True)

        async def save():
            pass
        c.manager.save_runtime = save
        saved = []

        async def save2():
            saved.append(1)
        c.manager.save_runtime = save2
        await c.release_all()
        assert a.sent == [] and saved == [1]                          # paused: left alone, but the running totals are still saved
        await c.release_all(force=True)
        assert [w.mode for w in a.sent] == [Mode.AUTO]                # safe mode: handed back anyway
    asyncio.run(go())


def test_handing_back_ends_the_command_watch_so_a_short_charge_is_not_judged_a_failure():
    async def go():
        c = bare()
        c.manager.confirmed.add("e")
        a = FakeAdapter(eco_cfg(), Actual(online=True, soc=40, power_w=0, mode=Mode.AUTO))
        st = coordinator.DeviceStatus(actual=a._actual)
        await c._apply_and_verify(a, st, Desired(Mode.CHARGE, 2000, target_soc=80), [])
        assert "e" in c.traces._open
        await c._apply_and_verify(a, st, Desired(Mode.AUTO), [])
        assert "e" not in c.traces._open and c.traces.results.get("e", []) == []
    asyncio.run(go())


def test_stuck_and_grid_sign_alerts_clear_when_the_battery_goes_offline():
    async def go():
        from hp.core.alerts import AlertTracker
        from hp.core.sanity import ChargeWatch
        c = bare()
        c.alerts, c.charge_watch, c.testing, c._event_state = AlertTracker(), ChargeWatch(after_s=60), set(), {}
        c.health = types.SimpleNamespace(degraded=lambda d: None)
        c.grid_events = types.SimpleNamespace(observe=lambda *a: None)
        c.trend = types.SimpleNamespace(update=lambda *a: None, warning=lambda *a: None)
        c.capacity = types.SimpleNamespace(observe=lambda *a: None, warning=lambda *a: None)
        c._cover_text = lambda: ""
        c.last_grid = 900.0
        sent = []

        async def notify(key, msg, raised):
            sent.append((key, raised))
        c._notify = notify
        cfg = eco_cfg()
        cfg.extra["driver"] = "ecoflow_stream"
        a = FakeAdapter(cfg, None)
        c.adapters = [a]
        st = coordinator.DeviceStatus(desired=Desired(Mode.CHARGE, 2000, target_soc=90), reason="schedule x",
                                      actual=Actual(online=True, soc=40, power_w=0, grid_w=-800.0), decision=coordinator.Decision.OK)
        c._snap.devices["e"] = st
        c.manager.paused = True                                       # paused: nothing is sent, so nothing can be "stuck"
        await c._check_alerts(0, [a])
        await c._check_alerts(120, [a])
        assert ("stuck:e", True) not in sent
        c.manager.paused = False
        c.charge_watch.forget("e")
        await c._check_alerts(300, [a])
        await c._check_alerts(420, [a])
        assert ("stuck:e", True) in sent                              # asked to charge, nothing happened for two minutes
        st.actual = Actual(online=False)
        await c._check_alerts(540, [a])
        assert ("stuck:e", False) in sent and "stuck:e" not in c.alerts.active()
        # told to hold, and it goes on discharging (#1196); not in a power cut
        for soc, now_s, off in ((60, 1000, True), (50, 1100, True), (50, 1200, False), (46, 1300, False)):
            assert ("nothold:e", True) not in sent
            st.desired, st.actual = Desired(Mode.HOLD), Actual(online=True, soc=soc, power_w=-900, grid_w=800.0, off_grid=off)
            await c._check_alerts(now_s, [a])
        assert ("nothold:e", True) in sent
        st.desired = Desired(Mode.AUTO)
        await c._check_alerts(1400, [a])
        assert ("nothold:e", False) in sent

        # what the battery itself reports is not "resolved" by a missed read (a power cut often takes the network too, #733)
        text = next(iter(X1_ALARMS.values()))
        st.actual = Actual(online=True, soc=40, power_w=-300, off_grid=True, alarms=(text,))
        await c._check_alerts(600, [a])
        assert ("grid:e", True) in sent
        for unread in (Actual(online=False), None, Actual(online=True, soc=40, power_w=-300, off_grid=None, alarms=(text,))):
            sent.clear()
            st.actual = unread
            await c._check_alerts(610, [a])
            assert "grid:e" in c.alerts.active() and not [k for k, _r in sent if k.startswith(("grid:", "alarm:"))], (unread, sent)
        st.actual = Actual(online=True, soc=40, power_w=0, off_grid=False)
        await c._check_alerts(620, [a])
        assert ("grid:e", False) in sent and "grid:e" not in c.alerts.active()
    asyncio.run(go())


def test_scrub_removes_keys_always_and_addresses_and_serials_when_strict():
    c = bare()
    cfg = eco_cfg()
    cfg.extra["connection"] = {"sn": "BKSERIAL0001", "access_key": "AKSECRET9876", "secret_key": "SKSECRET5432", "host": "nas.local"}
    c.adapters = [FakeAdapter(cfg, None)]
    c.manager.devices = {"old": {"connection": {"host": "10.9.9.9", "access_key": "OLDKEY12345"}}, "bad": "junk"}   # one that failed to build
    text = "err BKSERIAL0001 AKSECRET9876 SKSECRET5432 nas.local 10.1.2.3:80 OLDKEY12345 10.9.9.9 v1.2.3.4x"
    easy = c.scrub({"a": [text, ("t", text)]})
    flat = str(easy)
    assert "AKSECRET9876" not in flat and "SKSECRET5432" not in flat and "OLDKEY12345" not in flat    # keys: always
    assert "BKSERIAL0001" in flat and "10.1.2.3" in flat                                               # the user's own screen keeps these
    hard = c.scrub({"a": [text, ("t", text)]}, strict=True)
    flat = str(hard)
    for s in ("BKSERIAL0001", "AKSECRET9876", "SKSECRET5432", "nas.local", "10.1.2.3", "OLDKEY12345", "10.9.9.9"):
        assert s not in flat, s
    assert "v1.2.3.4x" in flat                                                                          # a version number is not an address
    assert c.scrub(5, strict=True) == 5 and c.scrub(None) is None
    # a serial is kept in capitals, but a battery may give it in small letters: hidden either way (#598)
    c.manager.devices["moved"] = {"connection": {"host": "10.9.9.8", "serial": "HJ7AB12CD34"}}
    out = str(c.scrub("read failed for hj7ab12cd34 and Hj7Ab12Cd34", strict=True))
    assert "hj7ab12cd34" not in out.lower() and out.count("<hidden>") == 2, out
    assert "hj7ab12cd34" in c.scrub("hj7ab12cd34"), "not strict: the user's own screen keeps it"
    # the logins of the IHD tab and of the vendors' apps too (#1052)
    c.manager.ihd_conf = {"anker": {"username": "me@example.com", "password": "ankerpass1", "server": "eu", "auth": {"auth_token": "0123456789abcdef", "ok": True, "where": "eu"}}, "octopus": {"account": "A-1234ABCD", "key": "sk_live_x1"},
                          "homewizard": [{"host": "p1.lan", "token": "hwtok99"}, "junk"], "tibber": None, "geo": {"username": "admin", "system_id": "sys-778"}}
    c.manager.hw_tokens = {"10.0.0.5": {"token": "plugtoken5"}}
    text = "me@example.com ankerpass1 A-1234ABCD sk_live_x1 p1.lan hwtok99 sys-778 plugtoken5 the admin password"
    assert c.scrub(text) == "me@example.com <hidden> A-1234ABCD <hidden> p1.lan <hidden> sys-778 <hidden> the admin password"
    assert c.scrub(text, strict=True) == "<hidden> " * 8 + "the admin password"
    assert c.scrub("eu 0123456789abcdef") == "eu <hidden>"
    c.manager.ihd_conf, c.manager.hw_tokens = {}, {}
    c.adapters, c.manager.devices = [], {}
    assert c.scrub("nothing kept", strict=True) == "nothing kept"


def test_a_shared_report_keeps_firmware_versions_that_look_like_addresses():
    """An X1's 1.0.19.16 went out as "<ip>" in a hardware report (#770)."""
    c = bare()
    c.adapters, c.manager.devices = [], {"e": {"connection": {"host": "1.0.19.17"}}}
    assert c.scrub("1.0.19.16", strict=True) == "<ip>", "nothing reports it: it could be an address"
    c._snap.devices["e"] = coordinator.DeviceStatus(actual=Actual(online=True, firmware="1.0.19.16"))
    c._snap.devices["off"] = coordinator.DeviceStatus()
    c.firmware = FirmwareLog({"seen": {"e": "1.0.19.16", "z": "1.0.19.17"}, "history": {"e": [["2026-12-01", "1.0.18.2", "1.0.19.16"]]}})
    c.meter_readings = {"m": types.SimpleNamespace(info={"firmware": "1.2.3.4"}), "n": types.SimpleNamespace(info={})}
    got = c.scrub({"firmware": "1.0.19.16", "event": "new firmware: 1.0.18.2 → 1.0.19.16", "meter": "1.2.3.4", "err": "10.1.2.3:502 at 1.0.19.17"}, strict=True)
    assert got == {"firmware": "1.0.19.16", "event": "new firmware: 1.0.18.2 → 1.0.19.16", "meter": "1.2.3.4", "err": "<ip>:502 at <hidden>"}, got


def test_auto_price_unit_is_decided_by_the_whole_table():
    from datetime import datetime, timedelta, timezone
    from hp.core.rates import RateTable, Slot, to_main_units
    t0 = datetime(2026, 11, 18, 0, 0, tzinfo=timezone.utc)
    slots = [Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * (i + 1)), p) for i, p in enumerate([3.5, 12.0, 30.0, 18.0])]   # pence, one slot under 5p
    me = types.SimpleNamespace(settings=types.SimpleNamespace(rates_unit="auto", export_price=4.1, export_rates_entity=""), _rates_entity=lambda: "")
    unit = coordinator.HomePowerCoordinator._unit(me, RateTable(slots))
    assert unit == "pence" and to_main_units(3.5, unit) == 0.035 and abs(to_main_units(4.1, unit) - 0.041) < 1e-9
    pounds = [Slot(t0, t0 + timedelta(minutes=30), 0.035), Slot(t0 + timedelta(minutes=30), t0 + timedelta(minutes=60), 0.30)]
    assert coordinator.HomePowerCoordinator._unit(types.SimpleNamespace(settings=types.SimpleNamespace(rates_unit="auto", export_price=0.04, export_rates_entity=""), _rates_entity=lambda: ""), RateTable(pounds)) == "main"
    assert coordinator.HomePowerCoordinator._unit(types.SimpleNamespace(settings=types.SimpleNamespace(rates_unit="pence", export_price=None)), None) == "pence"


def test_in_a_currency_of_small_units_five_or_more_a_kwh_is_a_price_not_pence(monkeypatch):
    """6.50 Kč a kWh was read as 0.065 (#1303)."""
    from hp.core.rates import RateTable
    from hp.core.settings import build

    def unit(symbol, **typed):
        me = types.SimpleNamespace(settings=build({"currency": symbol, **typed}), _rates_entity=lambda: "",
                                   hass=types.SimpleNamespace(states={}), _exp_table=None)
        return coordinator.HomePowerCoordinator._unit(me, RateTable(peak=typed["price_peak"], offpeak=typed["price_offpeak"]))
    for symbol in ("Kč", "¥", "HUF"):
        assert unit(symbol, price_peak=6.5, price_offpeak=3.0, export_price=1.5) == "main", symbol
    for symbol in ("£", "€", "kr", "zł"):
        assert unit(symbol, price_peak=28.0, price_offpeak=7.0, export_price=15.0) == "pence", symbol
    typed, right = (28, 7, 15, 2), (28.0, False, 28.0, 15.0, 2.0)
    assert _priced(monkeypatch, None, typed, 100.0, currency="Kč") == right              # a sensor that names no unit
    assert _priced(monkeypatch, "CZK/kWh", typed, 100.0, currency="Kč") == right          # one that does
    assert _priced(monkeypatch, "", typed, 100.0, listed=False, currency="¥") == right
    # blank prices filled from the price history of such a sensor: as they are, not times 100
    from datetime import datetime, timezone
    from hp.core.rates import Slot
    t = {"offpeak": 3.0, "peak": 6.5, "dear": None, "cheap_windows": []}
    now = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
    for symbol, k in (("Kč", 1), ("£", 100)):
        me = types.SimpleNamespace(settings=build({"currency": symbol}), hass=types.SimpleNamespace(states={}))
        got = coordinator.HomePowerCoordinator._fill(me, t, "sensor.now", [Slot(now, now, 6.5)], None, None, None, None, None, [], [])
        assert got[:2] == (6.5 * k, 3.0 * k), (symbol, got)


def test_a_device_reading_with_nan_is_cleaned_before_the_engine_sees_it():
    a = coordinator.HomePowerCoordinator._finite(Actual(online=True, soc=50.0, power_w=float("inf"), grid_w=float("nan"), pv_w=100.0))
    assert a.soc == 50.0 and a.power_w is None and a.grid_w is None and a.pv_w == 100.0


def test_a_power_no_home_could_have_is_no_reading():
    for bad in (-1e12, 2**31 - 1, 200_001.0):                 # a sensor's glitch, a misread register (#744)
        a = coordinator.HomePowerCoordinator._finite(Actual(online=True, power_w=bad, grid_w=bad, pv_w=bad, load_w=0.0))
        assert a.power_w is None and a.grid_w is None and a.pv_w is None and a.load_w == 0.0 and a.online
    assert coordinator.HomePowerCoordinator._finite(Actual(online=True, power_w=-50_000)).power_w == -50_000
    for t in (-100.0, 6553.5, float("nan")):             # #762: -100 °C would hold the battery as too cold to charge
        a = coordinator.HomePowerCoordinator._finite(Actual(online=True, temp_c=t, inner_temp_c=t * 2, soh=t, own_kwh=(-1.0, 5.0)))
        assert (a.temp_c, a.inner_temp_c, a.soh, a.own_kwh) == (None, None, None, None)
    # lifetime counters that both read 0 are ones the battery does not keep, not "never used" (#985); one alone is a new battery
    assert coordinator.HomePowerCoordinator._finite(Actual(online=True, own_kwh=(0.0, 0.0))).own_kwh is None
    assert coordinator.HomePowerCoordinator._finite(Actual(online=True, own_kwh=(0.5, 0.0))).own_kwh == (0.5, 0.0)
    a = Actual(online=True, temp_c=-12.0, inner_temp_c=88.0, soh=97.0, own_kwh=(1234.5, 1100.0))
    assert coordinator.HomePowerCoordinator._finite(a) == a


def test_a_charge_level_outside_0_to_100_is_no_reading():
    # an Anker register's 65535 or a wrong scale on a generic map: read as full, it would let a discharge pass the floor
    for bad in (65535.0, 100.5, -1.0, 650.0):
        assert coordinator.HomePowerCoordinator._finite(Actual(online=True, soc=bad, power_w=10.0)).soc is None
    for ok in (0.0, 100.0, 37.5):
        assert coordinator.HomePowerCoordinator._finite(Actual(online=True, soc=ok)).soc == ok


def test_export_price_comes_from_the_export_sensor_then_the_fixed_price_and_counts_in_the_unit():
    from datetime import datetime, timedelta, timezone
    from hp.core.rates import RateTable, Slot
    t0 = datetime(2026, 11, 18, 16, 0, tzinfo=timezone.utc)
    c = bare()
    c.settings = types.SimpleNamespace(rates_unit="auto", rates_entity="", export_rates_entity="", export_price=15.0, wear_cost=6.0, export_keep_pct=20)
    c._rates_entity = lambda: ""                                      # (no price sensor, and no Glow to take one from)
    imp = RateTable([Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * (i + 1)), p) for i, p in enumerate([30.0, 30.0, 7.0, 7.0])])
    c._exp_table = None
    assert c._export_price_now(imp, t0) == 0.15                     # the fixed export price, pence -> pounds
    c._exp_table = RateTable([Slot(t0, t0 + timedelta(minutes=30), 28.0)])
    assert c._export_price_now(imp, t0) == 0.28                     # the export sensor's slot wins
    assert c._export_price_now(imp, t0 + timedelta(hours=1)) == 0.15  # outside its slots: the fixed price again
    assert abs(c._wear(imp) - 0.06) < 1e-9 and c._buyback_price(imp, t0) == 0.07
    c.settings.wear_cost = None
    assert c._wear(imp) == 0.0


def test_buying_less_before_sun_saves_only_where_selling_pays_less_than_the_cheap_rate(monkeypatch):
    """#928: 7p nights and 15p export: filling up at night and selling the sun earned more, on four days of each season tried."""
    from datetime import datetime, time, timedelta
    from zoneinfo import ZoneInfo
    from hp.core.rates import RateTable, Slot
    uk = ZoneInfo("Europe/London")
    monkeypatch.setattr(sys.modules["homeassistant.util.dt"], "DEFAULT_TIME_ZONE", uk)
    day, c = datetime(2026, 12, 11, tzinfo=uk), bare()
    c._exp_table = None
    c.settings = types.SimpleNamespace(rates_unit="main", export_price=None, export_price_dear=0.30, export_price_cheap=0.02,
                                       engine=types.SimpleNamespace(export_limit_w=None))
    go = RateTable(peak=0.28, offpeak=0.07, offpeak_start=time(23, 30), offpeak_end=time(5, 30))
    agile = RateTable([Slot(day + timedelta(minutes=30 * i), day + timedelta(minutes=30 * i + 30), 0.10 + i / 1000) for i in range(96)])

    def saves(price, rates=go, hour=9):
        c.settings.export_price = price
        return c._forecast_saves(rates, day.replace(hour=hour))

    assert [saves(p) for p in (None, 0, 0.05, 0.072, 0.15)] == [True, True, True, None, False]
    assert saves(0.15, hour=3) is False and saves(0.05, hour=18) is True        # by what the sun is sold for at noon, whatever the hour is now
    assert saves(0.15, RateTable(peak=0.28)) is True and saves(0.15, None) is None and saves(0.15, RateTable()) is None
    c.settings.engine.export_limit_w = 800
    assert saves(0.15) is None and saves(0.05) is True                         # what a full battery leaves over may not all go out
    c.settings.engine.export_limit_w = None
    assert saves(0.15, agile) is None and saves(0.05, agile) is True             # half-hourly prices: some days, or always
    c._exp_table = agile
    assert saves(None, agile) is True and saves(None, go) is False


def test_export_pays_its_own_price_in_the_peak_and_the_cheap_hours_when_they_are_set(monkeypatch):
    # Flux pays more for export at the evening peak and less at night (#421); a price left empty falls back to the export price
    from datetime import datetime, time
    from zoneinfo import ZoneInfo
    from hp.core.rates import RateTable
    uk = ZoneInfo("Europe/London")
    day = datetime(2026, 12, 11, tzinfo=uk)
    monkeypatch.setattr(sys.modules["homeassistant.util.dt"], "DEFAULT_TIME_ZONE", uk)
    c = bare()
    c._exp_table = None
    c.settings = types.SimpleNamespace(rates_unit="main", export_price=0.15, export_price_dear=0.30, export_price_cheap=0.08)
    r = RateTable(peak=0.30, offpeak=0.18, offpeak_start=time(2), offpeak_end=time(5), dear=0.42, dear_windows=[(time(16), time(19))])
    assert c._export_price_now(r, day.replace(hour=17)) == 0.30
    assert c._export_price_now(r, day.replace(hour=3)) == 0.08
    assert c._export_price_now(r, day.replace(hour=12)) == 0.15
    assert c._export_price_now(None, day.replace(hour=17)) == 0.15                 # (no table: no hours to go by)
    c.settings.export_price_dear = c.settings.export_price_cheap = None
    assert c._export_price_now(r, day.replace(hour=17)) == 0.15 and c._export_price_now(r, day.replace(hour=3)) == 0.15


def test_the_price_chart_marks_the_peak_hours():
    from datetime import datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo
    from hp.core.rates import RateTable, Slot
    uk = ZoneInfo("Europe/London")
    now = datetime(2026, 12, 11, 12, 10, tzinfo=uk)
    c = bare()
    c._rates = lambda: RateTable(peak=0.30, offpeak=0.18, offpeak_start=time(2), offpeak_end=time(5), dear=0.42, dear_windows=[(time(16), time(19))])
    got = c._price_slots(now, 24)
    dear = [datetime.fromisoformat(x["start"]).astimezone(uk).strftime("%H:%M") for x in got if x["dear"]]
    assert dear == ["16:00", "16:30", "17:00", "17:30", "18:00", "18:30"] and not any(x["dear"] and x["cheap"] for x in got)
    # no hours typed: a sensor's prices of three levels or more mark their dearest; a two-rate tariff has no peak
    t0 = now.replace(minute=0).astimezone(timezone.utc)

    def table(prices):
        return RateTable([Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * (i + 1)), p) for i, p in enumerate(prices)])
    c._rates = lambda: table([0.18] * 4 + [0.30] * 8 + [0.42] * 4)
    assert [x["price"] for x in c._price_slots(now, 8) if x["dear"]] == [0.42] * 4
    c._rates = lambda: table([0.07] * 6 + [0.28] * 10)
    assert not any(x["dear"] for x in c._price_slots(now, 8))
    c._rates = lambda: table([0.07] * 6 + [0.28] * 9 + [0.29])            # (a price-now reading a penny over the standard rate)
    assert not any(x["dear"] for x in c._price_slots(now, 8))


def test_the_cheapest_price_is_worked_out_again_for_other_prices_and_another_time():
    from hp.coord_prices import PricesMixin
    from hp.core.rates import RateTable, Slot
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    def table(*p):
        return RateTable([Slot(t0 + timedelta(hours=12 * i), t0 + timedelta(hours=12 * i + 12), x) for i, x in enumerate(p)])
    c, a, b = types.SimpleNamespace(), table(5, 9, 9, 7), table(3, 9, 9, 9)
    get = lambda r, h: PricesMixin._cheapest_price(c, r, t0 + timedelta(hours=h))      # noqa: E731
    assert [get(a, 0), get(a, 0), get(b, 0), get(a, 0), get(a, 13), get(None, 0)] == [5, 5, 3, 5, 7, None]      # (kept for a cycle, #907)


def test_export_keep_level_covers_the_usual_use_until_the_cheapest_price():
    from datetime import datetime, timedelta, timezone
    from hp.core.rates import RateTable, Slot
    t0 = datetime(2026, 11, 18, 16, 0, tzinfo=timezone.utc)
    c = bare()
    c.settings = types.SimpleNamespace(rates_unit="main", export_price=None, export_keep_pct=20)
    c.adapters = [FakeAdapter(eco_cfg(power_control=True), None)]          # 5 kWh, minimum 10 %
    rates = RateTable([Slot(t0 + timedelta(hours=i), t0 + timedelta(hours=i + 1), 0.07 if i == 4 else 0.3) for i in range(6)])
    c.profile = types.SimpleNamespace(expected_wh=lambda start, hours, **_k: 500.0 * hours)   # 0.5 kW until the cheap slot 4 h away
    c.health = types.SimpleNamespace(overall=lambda did, last=None: None)              # no round trip measured yet
    assert c._export_keep_pct(rates, t0) == 10 + 40                        # 2 kWh of 5 kWh, above the battery's minimum
    c.health = types.SimpleNamespace(overall=lambda did, last=None: 64.0)             # 80 % one way: 2.5 kWh stored gives those 2 (#877)
    assert c._export_keep_pct(rates, t0) == 10 + 50
    c.adapters = []
    assert c._given() == 1.0
    c.adapters = [FakeAdapter(eco_cfg(power_control=True), None)]
    c.profile = types.SimpleNamespace(expected_wh=lambda start, hours, **_k: None)          # not learned yet: the setting holds
    assert c._export_keep_pct(rates, t0) == 20
    assert c._export_keep_pct(None, t0) == 20


def test_lasting_problems_get_stable_repair_ids_and_fall_back_to_notifications_without_repairs():
    a, b = coordinator.repair_id("offline:garage"), coordinator.repair_id("offline:garage_2")
    assert a != b and a == coordinator.repair_id("offline:garage") and a.startswith("offline_garage_")
    assert set(coordinator.repair_id("alarm:x1:Meter 1 comms failure (A6)")) <= set("abcdefghijklmnopqrstuvwxyz0123456789_")
    c = bare()
    c.hass = None
    assert c._repair("offline:garage", "Garage is offline", True) is False        # Repairs not available here: notify instead
    assert c._repair("summary_20261118", "daily summary", True) is False           # not a lasting problem


def test_published_prices_outlive_their_sensor(monkeypatch):
    """A price sensor that drops out: the prices it already gave still hold, in its own unit, until they run out (#800)."""
    coord_prices = sys.modules[coordinator.HomePowerCoordinator._export_table.__module__]
    c = bare()
    c._prices_seen, c._price_lists = {}, {}
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    monkeypatch.setattr(coord_prices, "dt_util", types.SimpleNamespace(utcnow=lambda: now, now=lambda: now, DEFAULT_TIME_ZONE=timezone.utc))
    lo = now.replace(minute=now.minute // 30 * 30)
    rates = [{"start": (lo + timedelta(minutes=30 * i)).isoformat(), "end": (lo + timedelta(minutes=30 * i + 30)).isoformat(),
              "value_inc_vat": 10.0 + i} for i in range(-2, 4)]
    states = {}
    c.hass = types.SimpleNamespace(states=types.SimpleNamespace(get=states.get))
    c.settings = types.SimpleNamespace(export_rates_entity="sensor.out", rates_unit="auto")

    def says(state, attributes=None):
        states["sensor.out"] = types.SimpleNamespace(state=state, attributes=attributes or {})
        return c._export_table()
    assert says("unavailable") is None                                             # never gave any
    assert len(says("10", {"rates": rates, "unit_of_measurement": "p/kWh"}).slots) == 6
    for gone in ("unavailable", "unknown"):
        assert [x.price for x in says(gone).slots] == [10.0, 11.0, 12.0, 13.0], gone       # those still to come
        assert coord_prices.own_kind(c, "sensor.out") == "pence"
    states.clear()
    assert len(c._export_table().slots) == 4 and coord_prices.own_kind(c, "sensor.out") == "pence"
    assert says("no prices") is None                                               # it is there and has none: not kept
    slots, unit = c._prices_seen["sensor.out"]
    c._prices_seen["sensor.out"] = ([x for x in slots if x.end <= now], unit)
    assert says("unavailable") is None                                             # all of them over
    c.settings.export_rates_entity = ""
    assert c._export_table() is None


def test_a_number_that_is_no_reading_is_refused():
    base = sys.modules[coordinator.Snapshot.__module__]
    for v in ("nan", "inf", 10 ** 400):
        with pytest.raises(ValueError, match="not a finite number"):
            base._real(v)
    assert base._real("2.5") == 2.5


def test_cheap_now_changes_only_with_the_price():
    """Judged from the start of the price under way, each price by how long it lasts (#805)."""
    c = bare()
    c.settings = types.SimpleNamespace(rates_unit="main")
    rates = sys.modules[coordinator.HomePowerCoordinator._export_table.__module__]
    t0 = datetime(2026, 12, 24, tzinfo=timezone.utc)
    prices = [0.21, 0.3, 0.1, 0.3, 0.2, 0.25] * 8
    table = rates.RateTable([rates.Slot(t0 + timedelta(hours=i), t0 + timedelta(hours=i + 1), p) for i, p in enumerate(prices)])
    for i in range(20):
        said = {c._is_cheap(table, t0 + timedelta(hours=i, minutes=m), prices[i]) for m in range(60)}
        assert said == {prices[i] < 0.21}, (i, said)
    # one minute at a silly price does not make the rest of the day cheap
    short = [rates.Slot(t0, t0 + timedelta(hours=12), 0.2), rates.Slot(t0 + timedelta(hours=12), t0 + timedelta(hours=12, minutes=1), 5.0),
             rates.Slot(t0 + timedelta(hours=12, minutes=1), t0 + timedelta(hours=18), 0.2), rates.Slot(t0 + timedelta(hours=18), t0 + timedelta(hours=24), 0.2)]
    assert c._is_cheap(rates.RateTable(short), t0, 0.2) is False


def test_load_rules_read_kilowatt_sensors_in_watts():
    c = bare()
    c._load_seen = {}
    st = {"sensor.ohme_power": types.SimpleNamespace(state="7.2", attributes={"unit_of_measurement": "kW"}),
          "sensor.heat_pump_power": types.SimpleNamespace(state="900", attributes={"unit_of_measurement": "W"}),
          "sensor.broken": types.SimpleNamespace(state="unavailable", attributes={"unit_of_measurement": "kW"}),
          "sensor.nan": types.SimpleNamespace(state="nan", attributes={})}
    c.hass = types.SimpleNamespace(states=types.SimpleNamespace(get=st.get))
    c.settings = types.SimpleNamespace(load_rules=[{"entity": "sensor.ohme_power", "block": "discharge", "above_w": 1000.0},
                                                   {"entity": "sensor.heat_pump_power", "block": "charge", "above_w": 1000.0},
                                                   {"entity": "sensor.broken", "block": "both", "above_w": 1.0},
                                                   {"entity": "sensor.nan", "block": "both", "above_w": 1.0}])
    assert c._load_blocks() == {"discharge"}                 # 7.2 kW is busy; 900 W is not; unreadable ones are not


def test_grid_event_ignores_an_all_day_calendar_entry():
    c = bare()
    st = {"calendar.saving": types.SimpleNamespace(state="on", attributes={"all_day": True, "start_time": "2026-03-01 00:00:00", "end_time": "2026-03-02 00:00:00"}),
          "binary_sensor.octo": types.SimpleNamespace(state="off", attributes={})}
    c.hass = types.SimpleNamespace(states=types.SimpleNamespace(get=st.get))
    c.settings = types.SimpleNamespace(event_entity="calendar.saving, binary_sensor.octo")
    c._event_seen = {}
    assert c._grid_event_on() is False
    st["calendar.saving"] = types.SimpleNamespace(state="on", attributes={"start_time": "2026-03-01 11:30:00", "end_time": "2026-03-01 12:30:00"})
    assert c._grid_event_on() is True
    st["calendar.saving"] = types.SimpleNamespace(state="off", attributes={})
    st["binary_sensor.octo"] = types.SimpleNamespace(state="on", attributes={})
    assert c._grid_event_on() is True
    for gone in ("unavailable", "unknown"):                         # drops out during its event: ten minutes more (#803)
        st["binary_sensor.octo"] = types.SimpleNamespace(state=gone, attributes={})
        assert c._grid_event_on() is True
    c._event_seen["binary_sensor.octo"] -= 600
    assert c._grid_event_on() is False and c._event_seen == {}
    st["binary_sensor.octo"] = types.SimpleNamespace(state="on", attributes={})
    assert c._grid_event_on() is True
    st["binary_sensor.octo"] = types.SimpleNamespace(state="off", attributes={})
    assert c._grid_event_on() is False                              # over
    st["binary_sensor.octo"] = types.SimpleNamespace(state="unavailable", attributes={})
    assert c._grid_event_on() is False


def test_a_failed_read_shows_stale_readings_until_the_offline_after_time():
    """Another Modbus client holding the battery for a moment must not make it look offline: the last reading is shown,
    marked stale, until reads have failed for the offline-after time (or the network says the battery is not there)."""
    c = bare()
    c.settings.offline_after_min = 5
    c._began = 0.0
    st = c._snap.devices["e"] = coordinator.DeviceStatus()
    good = Actual(online=True, soc=55.0, power_w=-300.0)
    c._note_link(st, good, 1000.0)
    st.actual = good
    assert c.link("e") == "online" and c.shown_actual("e") is good

    st.actual = Actual(online=False)
    c._note_link(st, st.actual, 1000.0 + 299)
    assert c.link("e") == "stale" and c.shown_actual("e") is good and c.shown_actuals()["e"] is good
    assert st.ok_mono == 1000.0                           # a failed read does not move the last good read on

    c._note_link(st, st.actual, 1000.0 + 300)
    assert c.link("e") == "offline" and c.shown_actual("e") is None

    c._note_link(st, good, 1400.0)                        # answers again
    assert c.link("e") == "online"
    st.actual = Actual(online=False, gone=True)           # the network says it is not there: offline at once
    c._note_link(st, st.actual, 1401.0)
    assert c.link("e") == "offline"
    st.actual = Actual(online=False)                      # next cycle a time-out instead: still offline, not back to stale
    c._note_link(st, st.actual, 1402.0)
    assert c.link("e") == "offline"


def test_a_battery_never_read_since_start_up_waits_before_showing_offline():
    c = bare()
    c.settings.offline_after_min = 1
    c._began = 500.0
    st = c._snap.devices["e"] = coordinator.DeviceStatus(actual=Actual(online=False))
    c._note_link(st, st.actual, 530.0)
    assert c.link("e") == "stale" and c.shown_actual("e") is None    # nothing to show yet, but not called offline
    c._note_link(st, st.actual, 560.0)
    assert c.link("e") == "offline"


def test_a_battery_added_but_not_read_yet_is_waiting_not_offline():
    c = bare()
    c._snap.devices["e"] = coordinator.DeviceStatus()
    assert c.link("e") == "stale" and c.shown_actual("e") is None
    assert c.link("missing") == "offline"


def test_x1_limit_state_round_trips_and_drops_originals_once_the_limit_is_gone():
    from hp.coord_base import x1_limits_keep, x1_limits_take
    state = {"x1lim:x1:export:3000": True, "x1orig:x1:export:2:6000": True, "x1lim:other:import:5": True, "unrelated": True}
    mine, orig = x1_limits_take(state, "x1")
    assert mine == {"export": 3000} and orig == {"export": [2, 6000]}
    assert set(state) == {"x1lim:other:import:5", "unrelated"}              # another battery's are left alone
    x1_limits_keep(state, "x1", mine, orig)
    assert x1_limits_take(dict(state), "x1") == (mine, orig)
    x1_limits_take(state, "x1")
    x1_limits_keep(state, "x1", {}, {"export": [2, 6000]})                    # HomePower's limit gone: no stray original kept
    assert not any(k.startswith(("x1lim:x1:", "x1orig:x1:")) for k in state)


def test_x1_limits_are_taken_off_when_the_option_is_switched_off():
    c = bare()
    calls = []

    class Drv:
        async def set_grid_limits(self, imp, exp, mine, orig):
            calls.append((imp, exp, dict(mine), dict(orig)))
            mine.clear(); orig.clear()
            return ["export limit back to 6000 W"]

    cfg = DeviceConfig("x1", "X1", "anker_x1", Capabilities(10000, 3000, 3000, 10), extra={"house_meter": True, "control_enabled": True})
    a = types.SimpleNamespace(config=cfg, driver=Drv())
    c._snap.devices["x1"] = coordinator.DeviceStatus(actual=Actual(online=True, soc=50))
    c._event_state = {"x1lim:x1:export:3000": True, "x1orig:x1:export:2:6000": True}
    c._last_limit_sync = -1e9                                                 # (not paused: FakeManager)
    c.settings = types.SimpleNamespace(x1_grid_limits=False, dry_run=False, engine=types.SimpleNamespace(import_limit_w=None, export_limit_w=3000))
    asyncio.run(c._sync_x1_limits(1000.0, [a]))
    assert calls == [(None, None, {"export": 3000}, {"export": [2, 6000]})]  # option off: HomePower's limit taken off
    assert not any(k.startswith(("x1lim:x1", "x1orig:x1")) for k in c._event_state)
    calls.clear()
    c._last_limit_sync = -1e9
    asyncio.run(c._sync_x1_limits(2000.0, [a]))
    assert calls == []                                                        # nothing of HomePower's left: nothing done


def test_one_x1_not_answering_does_not_stop_another_x1s_limits():
    """#317: each X1 on its own; the one that fails is tried again at the next sync."""
    c = bare()
    c._logged_failures = {}
    calls = []

    class Drv:
        def __init__(self, name, fail):
            self.name, self.fail = name, fail

        async def set_grid_limits(self, imp, exp, mine, orig):
            calls.append(self.name)
            if self.fail:
                raise OSError("no answer")
            return []

    ads = []
    for did, fail in (("x1a", True), ("x1b", False)):
        cfg = DeviceConfig(did, did, "anker_x1", Capabilities(10000, 3000, 3000, 10), extra={"house_meter": True, "control_enabled": True})
        ads.append(types.SimpleNamespace(config=cfg, driver=Drv(did, fail)))
        c._snap.devices[did] = coordinator.DeviceStatus(actual=Actual(online=True, soc=50))
    c._event_state = {}
    c._last_limit_sync = -1e9
    c.settings = types.SimpleNamespace(x1_grid_limits=True, dry_run=False, engine=types.SimpleNamespace(import_limit_w=5000, export_limit_w=3000))
    asyncio.run(c._sync_x1_limits(1000.0, ads))
    assert calls == ["x1a", "x1b"], calls
    assert "x1lim:x1a" in c._logged_failures


def test_deleting_an_x1_takes_its_limits_off_and_forgets_them_even_if_unreachable():
    c = bare()
    c.hass = object()
    calls = []

    class Drv:
        def __init__(self, fail):
            self.fail = fail

        async def set_grid_limits(self, imp, exp, mine, orig):
            calls.append((imp, exp, dict(mine), dict(orig)))
            if self.fail:
                raise OSError("no route to host")
            mine.clear(); orig.clear()
            return ["export limit back to 6000 W"]

    cfg = DeviceConfig("x1", "X1", "anker_x1", Capabilities(10000, 3000, 3000, 10), extra={"house_meter": True})
    for fail in (False, True):
        calls.clear()
        c.adapters = [types.SimpleNamespace(config=cfg, driver=Drv(fail))]
        c._event_state = {"x1lim:x1:export:3000": True, "x1orig:x1:export:2:6000": True, "x1lim:other:import:5": True}
        shown = []
        fake = types.ModuleType("homeassistant.components.persistent_notification")
        fake.async_create = lambda hass, message, **k: shown.append((message, k.get("notification_id")))
        comps = types.ModuleType("homeassistant.components")
        comps.persistent_notification = fake
        saved = {m: sys.modules.get(m) for m in ("homeassistant", "homeassistant.components", "homeassistant.components.persistent_notification")}
        sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))
        sys.modules["homeassistant.components"], sys.modules["homeassistant.components.persistent_notification"] = comps, fake
        try:
            asyncio.run(c.release_x1_limits("x1"))
        finally:
            for m, v in saved.items():
                if v is None:
                    sys.modules.pop(m, None)
                else:
                    sys.modules[m] = v
        assert calls == [(None, None, {"export": 3000}, {"export": [2, 6000]})]
        assert set(c._event_state) == {"x1lim:other:import:5"}       # the deleted battery's records go; another's stay
        # unreachable: nothing will retry once it is deleted, so the user is told (not only the log)
        assert [n for _m, n in shown] == (["homepower_x1_limits_x1"] if fail else []) and all("Anker app" in m for m, _n in shown)


def test_a_lasting_failure_in_the_control_loop_is_logged_once_not_every_cycle(caplog):
    import logging
    c = bare()
    c._logged_failures = {}
    caplog.set_level(logging.DEBUG)

    def fail(msg):
        try:
            raise ValueError(msg)
        except ValueError:
            c._log_failure("engine", "decision engine failed")
    for _ in range(5):
        fail("boom")
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and errors[0].exc_info                       # once, with its traceback; the rest at debug
    fail("a different problem")
    assert len([r for r in caplog.records if r.levelno >= logging.ERROR]) == 2   # a new failure is logged at once


def test_one_battery_that_cannot_be_shown_does_not_blank_the_view_for_the_others():
    c = bare()
    c._logged_failures = {}
    caps = Capabilities(5000, 3000, 3000, 10)
    good, bad = (types.SimpleNamespace(config=DeviceConfig(d, d.upper(), "anker_e5000_pro", caps, extra={})) for d in ("good", "bad"))
    c.adapters, c.schedules, c.overrides = [good, bad], [], {}
    c._snap.devices["good"] = coordinator.DeviceStatus(actual=Actual(online=True, soc=55.0))
    c._snap.devices["bad"] = coordinator.DeviceStatus(actual=Actual(online=True, soc=40.0))
    c.settings = types.SimpleNamespace(dry_run=False, offline_after_min=5)
    c.manager.pv_seen = set()
    c._has_solar = lambda cfg: False
    c._condition_ok = lambda e: True

    def pv_view(did):
        if did == "bad":
            raise ValueError("odd solar string data")
        return None
    c.pv_view = pv_view
    out = c.devices_view()
    assert out["good"]["online"] and out["good"]["soc"] == 55.0 and "view_error" not in out["good"]
    assert out["bad"] == {**out["bad"], "online": False, "view_error": True}
    assert set(c.devices_view(only="good")) == {"good"}


def test_one_battery_whose_alerts_fail_does_not_silence_the_others(monkeypatch):
    from hp.core.alerts import AlertTracker
    c = bare()
    c._logged_failures, c.testing, c.overrides = {}, set(), {}
    caps = Capabilities(5000, 3000, 3000, 10)
    good, bad = (types.SimpleNamespace(config=DeviceConfig(d, d.upper(), kind, caps, extra={}))
                 for d, kind in (("good", "anker_e5000_pro"), ("bad", "anker_x1")))
    for d in ("good", "bad"):
        c._snap.devices[d] = coordinator.DeviceStatus(actual=Actual(online=False), link="offline")
    c.alerts = AlertTracker()
    from hp.core.insights import GridEvents, Health, HealthTrend
    from hp.core.sanity import ChargeWatch
    c.charge_watch, c.health, c.grid_events, c.trend, c._event_state = ChargeWatch(), Health({}), GridEvents([]), HealthTrend({}), {}
    from core.capacity import CapacityLog
    c.capacity = CapacityLog()
    c._cover_text = lambda: ""
    c.settings = types.SimpleNamespace(dry_run=False)
    c.manager.pv_seen = set()
    sent = []

    async def notify(key, msg, on):
        sent.append(key)
    c._notify = notify
    import hp.coord_alerts as ca

    def hint(kind, *_more):
        if kind == "anker_x1":
            raise ValueError("a bug for this kind of battery")
        return None
    monkeypatch.setattr(ca, "offline_hint", hint)
    asyncio.run(c._check_alerts(10_000.0, [bad, good]))
    asyncio.run(c._check_alerts(10_070.0, [bad, good]))          # the offline alert waits a minute
    assert "offline:good" in c.alerts.active() and "offline:bad" not in c.alerts.active()
    assert set(c._logged_failures) == {"alerts bad"}                           # only the faulty battery failed


def test_a_hybrid_inverter_s_own_meter_is_the_house_s_once_it_reads_something():
    # #1000: "usual for this model" for inverters installed with a meter at the supply; one without it reads 0 for ever
    c = bare()
    caps = Capabilities(5000, 3000, 3000, 10)

    def bat(did, driver, **extra):
        return types.SimpleNamespace(config=DeviceConfig(did, did, driver, caps, extra={"driver": driver, **extra}))
    c.adapters = [bat("h", "huawei"), bat("s", "solis"), bat("yes", "sungrow", grid_meter="yes"), bat("no", "solax", grid_meter="no"),
                  bat("big", "sunsynk")]

    def ids(w):
        acts = {a.config.device_id: Actual(online=True, grid_w=w) for a in c.adapters}
        acts["big"] = Actual(online=True, grid_w=w, grid_metered=False)
        return [d for d, _ in c._house_batteries(acts, True)]
    assert ids(0.0) == ["yes"] and ids(None) == ["yes"]
    assert ids(-250.0) == ["yes", "h"]
    assert ids(0.0) == ["yes", "h"]                          # 0 is a reading of it now


def test_solar_a_battery_only_measures_is_not_its_own_panels():
    # a Sessy's clamps on the house's inverter (#996): taken for its own panels until then, and remembered
    c = bare()
    c.manager.pv_seen = {"sessy", "anker"}
    c._note_panels({"sessy": Actual(online=True, pv_ext_w=0.0), "anker": Actual(online=True, pv_w=0.0, pv_ext_w=900.0),
                    "off": Actual(online=False, pv_w=500.0), "own": Actual(online=True, pv_w=51.0)})
    assert c.manager.pv_seen == {"anker", "~ext:anker", "own"}


def test_batteries_are_handed_back_all_at_once_at_shutdown():
    import time as _t
    c = bare()
    c._retry_handback = set()
    caps = Capabilities(5000, 3000, 3000, 10)
    done = []

    class Slow:
        def __init__(self, did):
            self.config = DeviceConfig(did, did, "anker_e5000_pro", caps, extra={})

        async def apply(self, desired):
            await asyncio.sleep(0.3)                     # each battery takes a while to answer
            done.append(self.config.device_id)
    c.adapters = [Slow("a"), Slow("b")]
    for d in ("a", "b"):
        c._snap.devices[d] = coordinator.DeviceStatus(release_pending=True)

    async def save():
        pass
    c.manager.save_runtime = save
    t0 = _t.monotonic()
    asyncio.run(c.release_all(force=True))
    assert sorted(done) == ["a", "b"] and _t.monotonic() - t0 < 0.55      # together, not 0.3 s each one after the other


def test_hand_back_waits_for_a_command_already_going_out_and_closing_stops_later_ones():
    c = bare()
    c._retry_handback = set()
    caps = Capabilities(5000, 3000, 3000, 10)
    order = []

    class Bat:
        config = DeviceConfig("a", "a", "anker_e5000_pro", caps, extra={})

        async def apply(self, desired):
            order.append(desired.mode.name)
    c.adapters = [Bat()]
    c._snap.devices["a"] = coordinator.DeviceStatus(release_pending=True)

    async def save():
        pass
    c.manager.save_runtime = save

    async def cycle_sending():                     # a cycle's command phase, mid-way through a slow command
        async with c._send_lock():
            await asyncio.sleep(0.2)
            order.append("FORCE")

    async def go():
        t = asyncio.create_task(cycle_sending())
        await asyncio.sleep(0.05)
        await c.release_all(closing=True)
        await t
    asyncio.run(go())
    assert order == ["FORCE", "AUTO"], order          # the hand-back comes last, so the battery is left in its own control
    assert c._closing                                 # and no later cycle sends anything


def test_hand_back_button_and_safe_mode_pause_before_handing_back():
    # paused first: a cycle running in between must not force a battery again after it was handed back
    c = bare()
    seen = []

    async def release_all(force=False, closing=False):
        seen.append(("release", c.manager.paused))
    c.release_all = release_all

    async def set_paused(p):
        c.manager.paused = p
        seen.append(("pause", p))
    c.manager.set_paused = set_paused
    c.manager.paused = False
    c._log = lambda *a, **k: None
    asyncio.run(c._on_action(types.SimpleNamespace(data={"action": coordinator.ACTION_HAND_BACK})))
    assert seen == [("pause", True), ("release", True)], seen


def test_manual_overrides_are_kept_over_a_restart_and_damaged_or_naive_ones_dropped():
    from datetime import timedelta
    from hp.core.models import Desired, Mode
    c = bare()
    until = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    c.overrides = {"a": (Desired(Mode.CHARGE, 1500, 80), until), "b": (Desired(Mode.HOLD), until + timedelta(hours=1))}
    saved = c.dump_overrides()
    import json
    back = coordinator.HomePowerCoordinator._load_overrides(json.loads(json.dumps(saved)))
    assert back == c.overrides
    damaged = {"x": {"mode": "fly"}, "y": "nonsense", "z": {"mode": "hold", "until": "2026-06-01T12:00:00"},   # no time zone
               "w": {"mode": "charge", "until": "soon"}, "v": {"mode": "charge", "power_w": "lots", "until": until.isoformat()},
               "u": {"mode": "charge", "power_w": -500, "until": until.isoformat()},          # out of range: never sent
               "t": {"mode": "charge", "target_soc": 500, "until": until.isoformat()},
               "s": {"mode": "charge", "power_w": True, "until": until.isoformat()}}
    assert coordinator.HomePowerCoordinator._load_overrides({**saved, **damaged}) == c.overrides
    assert coordinator.HomePowerCoordinator._load_overrides(None) == {} and coordinator.HomePowerCoordinator._load_overrides([1]) == {}


def test_an_override_naming_a_monitor_only_battery_is_refused_not_silently_ignored():
    c = bare()
    caps = Capabilities(5000, 3000, 3000, 10)
    c.adapters = [types.SimpleNamespace(config=DeviceConfig("a", "Garage", "anker_e5000_pro", caps, extra={})),
                  types.SimpleNamespace(config=DeviceConfig("b", "Shed", "anker_e5000_pro", caps, extra={"control_enabled": False}))]
    c.overrides, c._log = {}, (lambda *a, **k: None)
    with pytest.raises(ValueError, match="Shed is monitor-only"):
        c.set_override(["a", "b"], Desired(Mode.HOLD), 10)
    assert c.overrides == {}                                   # nothing half applied
    c.set_override(None, Desired(Mode.HOLD), 10)               # "all batteries" still works: the monitor-only one is just not sent anything
    assert set(c.overrides) == {"a"}                           # ...nor shown as forced (Overview's "Manual until" chip)
    c.set_override(["a"], Desired(Mode.HOLD), 10)
    assert set(c.overrides) == {"a"}
    c.overrides = {}
    c.manager.safe = True
    with pytest.raises(ValueError, match="Safe mode is on"):
        c.set_override(["a"], Desired(Mode.CHARGE), 10)
    assert c.overrides == {}
    c.manager.safe = False


def test_an_override_naming_a_battery_that_cannot_take_that_mode_is_refused():
    c = bare()
    caps = Capabilities(5000, 3000, 3000, 10)
    stream = Capabilities(5000, 3000, 3000, 10, supported_modes=frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}))
    c.adapters = [types.SimpleNamespace(config=DeviceConfig("a", "Garage", "anker_e5000_pro", caps, extra={})),
                  types.SimpleNamespace(config=DeviceConfig("b", "Stream", "ecoflow_stream_ac", stream, extra={}))]
    c.overrides, c._log = {}, (lambda *a, **k: None)
    c.manager.safe = False
    with pytest.raises(ValueError, match="Stream cannot be told to discharge"):
        c.set_override(["a", "b"], Desired(Mode.DISCHARGE, 1000), 10)
    assert c.overrides == {}
    c.set_override(["b"], Desired(Mode.HOLD), 10)              # one it can take
    c.set_override(None, Desired(Mode.DISCHARGE, 1000), 10)    # "all batteries": the one that cannot is left to its own control
    assert {k: v[0].mode for k, v in c.overrides.items()} == {"a": Mode.DISCHARGE, "b": Mode.HOLD}   # (its own hold kept)
    c.overrides = {}
    c.adapters = c.adapters[1:]                                # only the one that cannot: "all batteries" would do nothing
    with pytest.raises(ValueError, match="no battery can be told to discharge"):
        c.set_override(None, Desired(Mode.DISCHARGE, 1000), 10)
    c.adapters = []
    with pytest.raises(ValueError, match="no battery can be told to hold"):
        c.set_override(None, Desired(Mode.HOLD), 10)
    assert c.overrides == {}


def test_a_forecast_with_a_plane_missing_is_not_taken_as_the_days_total():
    day, nxt = "2026-11-11", "2026-11-12"
    values = {"a_today": 4.0, "b_today": 6.0, "a_tom": 5.0, "b_tom": 7.0}
    me = types.SimpleNamespace(
        manager=types.SimpleNamespace(forecast_days={}), _forecast_kwh=lambda: None, _kwh=values.get,
        settings=types.SimpleNamespace(forecast_entity=""),
        _forecast_entities=lambda: {"today": ["a_today", "b_today"], "tomorrow": ["a_tom", "b_tom"]})
    ask = lambda: coordinator.HomePowerCoordinator._forecast_as_given(me, datetime(2026, 11, 11, 10, tzinfo=timezone.utc))
    values["b_today"] = values["b_tom"] = None
    assert ask() == {} and me.manager.forecast_days == {}          # half a forecast is not remembered as the whole
    values.update(b_today=6.0, b_tom=7.0)
    assert ask() == {day: 10.0, nxt: 12.0}
    values["b_today"] = values["b_tom"] = None                     # one plane drops out: the last whole figures stand
    assert ask() == {day: 10.0, nxt: 12.0}
    me._forecast_entities = lambda: {"today": [], "tomorrow": []}  # none found by themselves: tomorrow's is only kept for...
    assert ask() == {day: 10.0}
    me.settings.forecast_entity = "sensor.fc"                      # ...a sensor chosen in Settings that has dropped out (#802)
    assert ask() == {day: 10.0, nxt: 12.0}


def test_a_forecast_sensor_in_any_energy_unit():
    st = lambda v, u: types.SimpleNamespace(state=v, attributes={"unit_of_measurement": u})
    states = {"wh": st("20000", "Wh"), "mwh": st("0.02", "MWh"), "none": st("20", None)}
    me = types.SimpleNamespace(hass=types.SimpleNamespace(states=states), settings=types.SimpleNamespace(forecast_entity=""))
    C = coordinator.HomePowerCoordinator
    for k in states:
        me.settings.forecast_entity = k
        assert C._kwh(me, k) == pytest.approx(20) and C._forecast_kwh(me) == pytest.approx(20), k


def test_a_battery_at_its_own_charge_ceiling_is_not_said_to_ignore_a_charge():
    """Told to charge to 100 %, a battery that stops at its own limit (Solarbank: 95 %), or says it can take no charge now
    (an Anker's available charging power 0), is not "told to charge but is not charging"."""
    async def go():
        from hp.core.alerts import AlertTracker
        from hp.core.sanity import ChargeWatch
        c = bare()
        c.alerts, c.charge_watch, c.testing, c._event_state = AlertTracker(), ChargeWatch(after_s=60), set(), {}
        c.health = types.SimpleNamespace(degraded=lambda d: None)
        c.grid_events = types.SimpleNamespace(observe=lambda *a: None)
        c.trend = types.SimpleNamespace(update=lambda *a: None, warning=lambda *a: None)
        c.capacity = types.SimpleNamespace(observe=lambda *a: None, warning=lambda *a: None)
        c._cover_text = lambda: ""
        c.last_grid = 900.0
        sent = []

        async def notify(key, msg, raised):
            sent.append((key, raised))
        c._notify = notify
        cfg = eco_cfg()
        cfg.extra["driver"] = "ecoflow_stream"
        a = FakeAdapter(cfg, None)
        c.adapters = [a]
        c.manager.paused = False
        a_little = "schedule 'x' (trimmed for export limit)" + coordinator.A_LITTLE
        for act, w in ((Actual(online=True, soc=95, power_w=0, grid_w=-800.0, limits=(95, 10, 10, False)), 2000),
                       # no Hold: charged with 100 W only to stand still, which reads as less (#1424)
                       (Actual(online=True, soc=80, power_w=40, grid_w=-800.0), 100), (Actual(online=True, soc=80, power_w=0, grid_w=-800.0), 50),
                       (Actual(online=True, soc=80, power_w=0, grid_w=-800.0, avail_charge_w=0.0), 2000),
                       # asked for only 40 W (all a cold battery offers): charging that slowly reads as not charging
                       (Actual(online=True, soc=80, power_w=40, grid_w=-800.0, avail_charge_w=40.0), 40)):
            c._snap.devices["e"] = coordinator.DeviceStatus(desired=Desired(Mode.CHARGE, w, target_soc=100), reason=a_little if w == 100 else a_little + " (cold (3 °C): charging at half power)" if w == 50 else "schedule x",
                                                            actual=act, decision=coordinator.Decision.OK)
            c.charge_watch.forget("e")
            await c._check_alerts(0, [a])
            await c._check_alerts(300, [a])
            assert ("stuck:e", True) not in sent, act
        c._snap.devices["e"].actual = Actual(online=True, soc=80, power_w=0, grid_w=-800.0, avail_charge_w=1800.0)
        c._snap.devices["e"].desired = Desired(Mode.CHARGE, 2000, target_soc=100)
        c.charge_watch.forget("e")
        await c._check_alerts(600, [a])
        await c._check_alerts(900, [a])
        assert ("stuck:e", True) in sent, "one that can charge, and does not, still is"
    asyncio.run(go())


def test_a_diverted_load_that_cannot_be_switched_off_while_stopping_stays_remembered():
    """Stopping must finish even when the load does not answer; it stays remembered, so the next start switches it off."""
    from hp.core.insights import Diverter
    c = bare()

    async def fail(*a, **k):
        raise OSError("switch gone")
    c.hass = types.SimpleNamespace(services=types.SimpleNamespace(async_call=fail))
    c.diverter, c._divert_entity, c._divert_told_off = Diverter(), "switch.immersion", {}
    c.appliances = {}
    c.diverter.on, c.manager.divert_on = True, "switch.immersion"
    asyncio.run(c._release_diverter())
    assert c.diverter.on and c.manager.divert_on == "switch.immersion"
    c.diverter.on = False
    asyncio.run(c._release_diverter())                              # nothing on: nothing to do


def test_a_diverted_load_is_switched_off_until_its_switch_reads_off():
    """A switch that is unavailable takes no command and gives no error: the load would run on the grid from then on (#826)."""
    from hp.core.insights import Diverter
    c, ent = bare(), "switch.immersion"
    state = {ent: "off"}
    sent, logs = [], []

    async def call(domain, service, data, **k):
        sent.append(service)
        if state[data["entity_id"]] != "unavailable" and not stuck:
            state[data["entity_id"]] = "on" if service == "turn_on" else "off"

    async def nothing(*a, **k):
        return None
    stuck = []
    c.hass = types.SimpleNamespace(services=types.SimpleNamespace(async_call=call), async_create_task=lambda x: x.close(),
                                   states=types.SimpleNamespace(get=lambda e: types.SimpleNamespace(state=state[e]) if e in state else None))
    c.manager.divert_on, c.manager.save_runtime = "", nothing
    c.diverter, c._divert_entity, c._divert_told_off, c._paid_now, c._cheap_now = Diverter(), ent, {}, False, False
    c.appliances = {}
    c._divert_power, c._log, c._divert_restored = nothing, lambda _w, msg: logs.append(msg), False
    c._combined, c.shown_actuals = lambda _a: {"soc": 100.0}, lambda: {}
    c.settings = types.SimpleNamespace(divert_entity=ent, divert_cheap=False, divert_export_w=500, divert_min_soc=95, dry_run=False)

    def go(t0, t1, grid):
        async def run():
            for t in range(t0, t1, 10):
                await c._divert(float(t), {}, grid)
        asyncio.run(run())
    state[ent] = "unavailable"
    go(0, 200, -2000.0)
    assert not sent and not c.diverter.on and not c.manager.divert_on       # not taken as running while it does not answer
    state[ent] = "off"
    go(200, 400, -2000.0)
    assert sent == ["turn_on"] and state[ent] == "on" and c.manager.divert_on == ent
    state[ent] = "unavailable"
    go(400, 700, 3000.0)
    assert sent == ["turn_on", "turn_off"] and c.manager.divert_on == ent       # remembered over a restart too
    state[ent] = "on"
    go(700, 720, 3000.0)
    assert state[ent] == "off" and not c.manager.divert_on and not c._divert_told_off and "still on" in logs[-1]
    state[ent] = "on"                                                            # the user's own, later
    go(720, 900, 3000.0)
    assert state[ent] == "on" and sent.count("turn_off") == 2
    # one that does not carry it out is told again once a minute, and one not wanted any more is given up
    c.diverter.on, c.manager.divert_on = True, ent
    stuck.append(1)
    go(900, 1200, 3000.0)
    assert 3 <= sent.count("turn_off") - 2 <= 4
    # stopping: not seen off, so the next start does it
    asyncio.run(c._release_diverter())
    assert c.manager.divert_on == ent and "tried again when it starts" in logs[-1]
    stuck.clear()
    asyncio.run(c._release_diverter())
    assert not c.manager.divert_on and state[ent] == "off"
    # spare solar again before it was seen off: it is wanted on
    c._divert_told_off[ent], state[ent] = 1200.0, "unavailable"
    c.diverter.on, c.manager.divert_on = False, ent
    go(1200, 1210, -2000.0)
    state[ent] = "off"
    c._divert_told_off[ent] = 1210.0
    state[ent] = "unknown"
    go(1210, 1400, -2000.0)
    assert state[ent] == "on" and not c._divert_told_off and c.manager.divert_on == ent
    # another load picked: the old one is switched off
    c.settings.divert_entity, state["switch.b"] = "switch.b", "off"
    go(1400, 1420, 3000.0)
    assert state[ent] == "off" and not c.manager.divert_on
    # one that does not go on is told again once a minute too (#1148); switched off by the user once it ran, it stays off
    sent.clear()
    stuck.append(1)
    go(1420, 1740, -2000.0)
    assert 3 <= sent.count("turn_on") <= 4 and state["switch.b"] == "off" and "still off" in logs[-1]
    stuck.clear()
    go(1740, 1820, -2000.0)
    assert state["switch.b"] == "on" and c._divert_told_on is None
    state["switch.b"] = "off"
    sent.clear()
    go(1820, 2000, -2000.0)
    assert not sent and state["switch.b"] == "off"
    # after a restart: remembered as on, and its switch reads off: switched on again while there is spare solar
    c.settings.divert_entity, c._divert_entity, c._divert_restored = ent, ent, True
    c.diverter.on, c.manager.divert_on, state[ent] = True, ent, "unavailable"
    go(1500, 1510, -2000.0)
    assert c._divert_restored and c.diverter.on                    # not known yet
    state[ent] = "off"
    go(1510, 1700, -2000.0)
    assert state[ent] == "on" and c.manager.divert_on == ent and not c._divert_restored


def test_a_damaged_saved_setting_is_said_and_left_at_its_default(caplog):
    # a hand-edited or damaged stored setting must not stop HomePower loading: it is left at its default, and said (#647)
    import logging
    with caplog.at_level(logging.WARNING):
        Coord._say_damaged({"offline_after_min": "x", "import_limit_w": 4000})
        Coord._say_damaged({"import_limit_w": 4000})
    said = [r.getMessage() for r in caplog.records]
    assert said == ["these saved settings cannot be used and are left at their defaults until saved again: offline_after_min"], said


class _CancelledReader(FakeAdapter):
    async def read(self):
        raise asyncio.CancelledError          # a driver's own CancelledError (#682): nothing cancelled the update


def test_a_read_ending_in_a_cancellation_of_the_drivers_own_is_a_failed_read_not_a_stopped_update():
    # #682, seen live: the X1's read ended in a CancelledError of its own; it went through `except Exception` and ended every
    # update, so Home Assistant showed every battery's sensors unavailable with nothing in the log
    c = bare()
    c.testing, c._started = set(), True
    a = _CancelledReader(eco_cfg(), None)
    got = asyncio.run(c._read(a))
    assert got.online is False and "CancelledError" in c._read_fails["e"]


def test_a_battery_failing_on_and_off_warns_once_an_hour(caplog, monkeypatch):
    # #1329: the same warning and traceback was logged at each drop, hundreds of times a day
    import logging
    c = bare()
    c.testing, c._started = set(), True
    clock = [1000.0]
    monkeypatch.setattr(coordinator, "_time", types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0]))

    class Flaky(FakeAdapter):
        err: Exception | None = None

        async def read(self):
            if self.err is not None:
                raise self.err
            return Actual(online=True, soc=50.0)
    a = Flaky(eco_cfg(), None)

    def drop(err, at):
        clock[0], a.err = at, err
        assert not asyncio.run(c._read(a)).online and "x" in c._read_fails["e"]
        a.err = None
        assert asyncio.run(c._read(a)).online and not c._read_fails
    with caplog.at_level(logging.DEBUG):
        for at in (1000.0, 1100.0, 4599.0, 4600.0):
            drop(ValueError("x1"), at)
        drop(KeyError("x2"), 4610.0)                     # another kind of error: at once
        drop(ValueError("x3"), 4620.0)                   # and the two by turns: not each time
        drop(KeyError("x2"), 4630.0)
    levels = [r.levelname for r in caplog.records if "could not read it" in r.getMessage()]
    assert levels == ["WARNING", "DEBUG", "DEBUG", "WARNING", "WARNING", "DEBUG", "DEBUG"], levels


def test_a_read_says_whether_zero_degrees_is_a_real_reading():
    # #994: whole degrees pass through 0 on the way down; a register with no value reads 0 as well
    c = bare()
    c.testing, c._started = set(), True

    class Cold(FakeAdapter):
        t = 0.0

        async def read(self):
            return Actual(online=True, soc=50.0, temp_c=self.t)
    a = Cold(eco_cfg(), None)
    assert not asyncio.run(c._read(a)).temp_zero
    a.t = 1.0
    assert not asyncio.run(c._read(a)).temp_zero
    a.t = 0.0
    assert asyncio.run(c._read(a)).temp_zero


def test_a_read_stopped_because_the_update_itself_is_cancelled_still_stops():
    c = bare()
    c.testing, c._started = set(), True
    started = asyncio.Event()

    class Slow(FakeAdapter):
        async def read(self):
            started.set()
            await asyncio.sleep(3600)

    async def go():
        task = asyncio.ensure_future(c._read(Slow(eco_cfg(), None)))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(go())
    assert "e" not in c._read_fails


def test_a_battery_that_does_not_answer_holds_up_the_others_only_once(monkeypatch):
    # #1020, seen live: EcoFlow's cloud took 10-15 s to fail each time, and every battery was read every 20 s instead of every 10
    monkeypatch.setattr(coordinator, "BRIEF_S", 0.05)
    c = bare()
    c.testing, c._started = set(), True

    class Slow(FakeAdapter):
        """Answers when told to."""
        asked = ended = 0

        async def read(self):
            self.asked += 1
            self.answer = asyncio.get_running_loop().create_future()
            try:
                return await self.answer
            finally:
                self.ended += 1

    async def go():
        a = Slow(eco_cfg(), None)
        off, on = Actual(online=False), Actual(online=True, soc=50.0)

        async def cycle(says=None, after=0.0, **kw):
            task = asyncio.ensure_future(c._read(a, **{"cycle": True, **kw}))
            await asyncio.sleep(after)
            if says is not None:
                a.answer.set_result(says) if isinstance(says, Actual) else a.answer.set_exception(says)
            return await asyncio.wait_for(task, 10)

        assert not (await cycle(off, after=0.1)).online and "e" in c._slow_fail      # the first time it is waited for
        for _ in range(3):
            assert not (await cycle()).online and a.asked == 2                       # then briefly, and asked once
        a.answer.set_result(on)
        assert (await cycle()).online and a.asked == 2                               # its answer is taken by the next cycle
        assert "e" not in c._slow_fail and not c._reading
        assert (await cycle(on, after=0.1)).online                                   # slow, but it works: waited for, as before

        await cycle(off, after=0.1), await cycle()
        assert "e" in c._reading
        assert (await cycle(on, after=0.1, cycle=False)).online                      # after a command: a reading of its own, waited for
        assert a.asked == 6 and a.ended == 6 and not c._reading
        await cycle(off, after=0.01)
        assert "e" not in c._slow_fail                                               # it failed at once: that holds nobody up

        await cycle(off, after=0.1), await cycle()
        b = Slow(eco_cfg(), None)                                                    # set up anew meanwhile: its old read is not taken
        task = asyncio.ensure_future(c._read(b, cycle=True))
        await asyncio.sleep(0.01)
        b.answer.set_result(on)
        assert (await task).online and b.asked == 1 and a.ended == a.asked

        task = asyncio.ensure_future(c._read(b, cycle=True))                         # the update itself is stopped: so is the read
        await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.wait({task})
        await asyncio.sleep(0.01)
        assert task.cancelled() and b.ended == b.asked == 2 and not c._reading

        monkeypatch.setattr(coordinator, "READ_TIMEOUT_S", 0.2)                      # one that never answers is given up, in the end
        assert not (await cycle()).online and "longer than" in c._read_fails["e"]
        while a.asked < 12:
            await cycle()
            assert a.ended >= a.asked - 1                                            # each stopped before the next is started

        c._drop_reads([a])
        while "e" not in c._reading:
            await cycle()
        c._drop_reads([a])
        assert "e" in c._reading
        c._drop_reads([])                                                            # removed, or HomePower stops
        await asyncio.sleep(0.01)
        assert not c._reading and a.ended == a.asked
        monkeypatch.setattr(coordinator, "READ_TIMEOUT_S", 9)
        await cycle()
        a.answer.set_exception(RuntimeError("no"))                                   # failed after all, and by then not wanted
        await asyncio.sleep(0.01)
        c._drop_reads([])
        assert not c._reading
    asyncio.run(go())


def test_a_meter_read_ending_in_a_cancellation_of_its_own_is_a_failed_reading():
    c = bare()
    failures = []
    c._log_failure = lambda *a, **k: failures.append(a)

    class Src:
        async def read(self):
            raise asyncio.CancelledError

    c.meters = [({"meter_id": "m1", "name": "Meter", "kind": "shelly_em"}, Src())]
    c._meter_good, c.meter_readings = {}, {}
    asyncio.run(c._read_meters())
    assert failures and failures[0][0] == "meter m1"


def test_a_meter_read_stopped_because_the_update_itself_is_cancelled_still_stops():
    c = bare()
    failures = []
    c._log_failure = lambda *a, **k: failures.append(a)
    started = asyncio.Event()

    class Slow:
        async def read(self):
            started.set()
            await asyncio.sleep(3600)

    c.meters = [({"meter_id": "m1", "name": "Meter", "kind": "shelly_em"}, Slow())]
    c._meter_good, c.meter_readings = {}, {}

    async def go():
        task = asyncio.ensure_future(c._read_meters())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(go())
    assert failures == []                                       # not the meter's failure


def test_day_plan_export_limit_takes_the_x1s_own_only_when_asked():
    # #687: an installer's export limit read from an X1 that measures the house; HomePower's own (#686) always counts
    caps = Capabilities(10000, 5000, 5000, 5, frozenset({Mode.AUTO, Mode.DISCHARGE}), True)

    def x1(did, lim, online=True, **extra):
        return DeviceConfig(did, did, "anker", caps, extra={"house_meter": True, **extra}), Actual(online=online, export_limit_w=lim)
    c = bare()
    devs = [x1("a", 3600.0), x1("b", 3000.0, online=False), x1("c", 2000.0, grid_meter="no"), x1("d", None)]
    sb = DeviceConfig("s", "s", "anker", caps, extra={})                   # a Solarbank: no house meter
    c.adapters = [FakeAdapter(cfg, a) for cfg, a in devs] + [FakeAdapter(sb, None)]
    actuals = {cfg.device_id: a for cfg, a in devs} | {"s": Actual(online=True, export_limit_w=1000.0)}
    assert c._x1_export_limit(actuals) == 3600.0                           # offline, not the house's, unknown: left out
    assert c._x1_export_limit({}) is None
    c.settings = types.SimpleNamespace(engine=types.SimpleNamespace(export_limit_w=None), x1_export_limit_plan=False)
    assert c._plan_export_limit(actuals) is None                           # off by default
    c.settings.x1_export_limit_plan = True
    assert c._plan_export_limit(actuals) == 3600.0
    c.settings.engine.export_limit_w = 5000
    assert c._plan_export_limit(actuals) == 3600.0                         # the lower of the two
    c.settings.engine.export_limit_w = 3000
    assert c._plan_export_limit(actuals) == 3000.0
    c.settings.x1_export_limit_plan = False
    assert c._plan_export_limit(actuals) == 3000.0
    c.settings.x1_export_limit_plan = True
    actuals["a"] = Actual(online=True, export_limit_w=0.0)                 # fixed at 0 W: no export at all, not "no limit" (#693)
    assert c._x1_export_limit(actuals) == 0.0 and c._plan_export_limit(actuals) == 0.0


def test_glow_call_with_an_answer_not_shaped_as_documented_costs_only_that_call(monkeypatch):
    core = sys.modules["homeassistant.core"]
    if not hasattr(core, "callback"):                           # (the stub above: the Glow module only needs it to import)
        monkeypatch.setattr(core, "callback", lambda f: f, raising=False)
    from hp.ihd_glow import _Calls

    async def bad():
        return {}["missing"]

    async def good():
        return 5

    calls = _Calls()
    assert asyncio.run(calls(bad())) == (False, None)
    assert calls.failed == 1 and calls.last_error.startswith("unexpected answer: KeyError")
    assert asyncio.run(calls(good())) == (True, 5) and calls.made == 2


def test_an_export_sensor_in_another_unit_than_the_import_one_is_read_in_its_own():
    """#709: the unit was taken from the import sensor for both."""
    from datetime import datetime, timedelta, timezone
    from hp.core.rates import RateTable, Slot
    t0 = datetime(2026, 11, 18, 16, 0, tzinfo=timezone.utc)

    def price(imp_unit, imp, exp_unit, exp, rates_unit="auto"):
        c = bare()
        units = {"sensor.imp": imp_unit, "sensor.exp": exp_unit}
        c.hass = types.SimpleNamespace(states=types.SimpleNamespace(
            get=lambda e: types.SimpleNamespace(state="1", attributes={"unit_of_measurement": units[e]}) if e in units else None))
        c.settings = types.SimpleNamespace(rates_unit=rates_unit, rates_entity="sensor.imp", export_rates_entity="sensor.exp", export_price=None)
        c._rates_entity = lambda: "sensor.imp"
        table = RateTable([Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * (i + 1)), imp) for i in range(16)])
        c._exp_table = RateTable([Slot(t0, t0 + timedelta(minutes=30), exp)])
        return round(c._price_now(table, t0), 4), round(c._export_price_now(table, t0), 4)

    assert price("GBP/kWh", 0.25, "p/kWh", 15.0) == (0.25, 0.15)
    assert price("p/kWh", 25.0, "GBP/kWh", 0.15) == (0.25, 0.15)
    assert price(None, 0.25, "p/kWh", 15.0) == (0.25, 0.15)             # the import sensor says nothing: plainly pounds
    assert price(None, 3.5, "p/kWh", 4.0) == (0.035, 0.04)              # and here plainly pence
    assert price("p/kWh", 25.0, None, 15.0) == (0.25, 0.15)             # the export sensor says nothing: as the import one
    assert price("p/kWh", 25.0, "p/kWh", 15.0, "pence") == (0.25, 0.15)


def test_the_round_trip_is_the_batteries_own_once_measured():
    """#880: by their size; one not measured yet counts at the usual 85 %."""
    c = bare()
    c.adapters = [types.SimpleNamespace(config=types.SimpleNamespace(device_id=d, caps=Capabilities(wh, 3000, 3000, 10), extra={})) for d, wh in (("a", 30000), ("b", 10000))]
    c.health = types.SimpleNamespace(overall=lambda did, last=None: {"a": 65.0}.get(did))
    assert abs(c._round_trip() - (0.65 * 3 + 0.85) / 4) < 1e-9
    assert c._given(c.adapters[1:]) == 1.0 and abs(c._given() - (0.65 ** 0.5 * 3 + 1) / 4) < 1e-9          # (of some of them: #877)
    c.health = types.SimpleNamespace(overall=lambda did, last=None: None)
    assert c._round_trip() == 0.85
    c.adapters = []
    assert c._round_trip() == 0.85


def test_energy_nothing_buys_back_is_sold_only_for_a_good_price():
    """#914: no goal, no charge schedule, nothing bought lately: what is sold is not bought back at the cheapest price."""
    from datetime import datetime, time, timedelta, timezone
    from hp.core.energy import Ledger
    from hp.core.engine import DevIn, Settings, World, compute
    from hp.core.goals import Goal
    from hp.core.models import DeviceConfig, Mode
    from hp.core.rates import RateTable, Slot
    from hp.core.schedule import ScheduleEntry
    t0 = datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc)
    c = bare()
    caps = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
    c.adapters = [types.SimpleNamespace(config=types.SimpleNamespace(device_id="a", caps=caps, extra={}))]
    c.settings = types.SimpleNamespace(export_keep_pct=0, x1_export_limit_plan=False, rates_unit="main", wear_cost=None, event_charge_pct=0, engine=types.SimpleNamespace(
        export_discharge=True, hold_for_dearer=False, zero_import_device=None, export_limit_w=None))
    c.profile = types.SimpleNamespace(expected_wh=lambda t, h, **_k: 400.0 * h)
    c.health = types.SimpleNamespace(overall=lambda did, last=None: None)
    c.goals, c.schedules, c.ledger, c._exp_table = [], [], Ledger(), None
    sells = [0.1]
    c._export_price_now = lambda rates, t: sells[0]
    table = RateTable([Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * i + 30), 0.02 if i == 30 else 0.3) for i in range(40)])
    act = {"a": Actual(online=True, soc=90.0)}
    plan = c._day_plan(table, t0, act)
    assert plan.export_wh == 0 and plan.export_now_w == 0 and plan.room_wh is None and abs(plan.sell_above - 0.5 * (39 * 0.3 + 0.02) / 40) < 1e-9
    sells[0] = 0.2                                                       # over half the usual price: sold, and why is said
    plan = c._day_plan(table, t0, act)
    assert plan.export_now_w > 0 and plan.sell_above > plan.threshold

    def why(p):
        d = DevIn(DeviceConfig("a", "a", "x", caps, extra={}), Actual(online=True, soc=90), controllable=True)
        return compute(World(now=t0, devices=[d], rates=table, day_plan=p, export_price_now=0.2, buyback_price=0.02, price_now=0.3, grid_w=300.0,
                             settings=Settings(export_discharge=True))).reasons["a"]
    assert "sold above 0.146, as it is not simply bought back" in why(plan), why(plan)
    sells[0] = 0.1
    c.__class__ = type("AtHome", (type(c),), {"away": False})
    goal = Goal("g", frozenset(), 90, time(7))
    for goals, schedules, days in (([goal], [], {}), ([], [ScheduleEntry("s", "a", time(1), time(5), Desired(Mode.CHARGE, 3000))], {}),
                                   ([], [], {"2026-11-15": {"charged": 5.0, "grid": 4.0}})):
        c.goals, c.schedules, c.ledger = goals, schedules, Ledger(days)
        plan = c._day_plan(table, t0, act)
        assert plan.export_now_w > 0 and plan.sell_above == plan.threshold, (goals, schedules, days)
    assert "buying back costs 0.020" in why(plan)
    # nor does a schedule that will not run (its date gone, out of season, on other days), or one for batteries it does nothing to (#1240)
    c.goals, c.ledger = [], Ledger({})
    every = dict(id="s", device_ids=frozenset(), start=time(1), end=time(5), desired=Desired(Mode.CHARGE, 3000))
    day = t0.date()
    for more, want in (({}, True), ({"on_date": day - timedelta(days=7)}, False), ({"on_date": day + timedelta(days=1)}, True),
                       ({"on_date": day + timedelta(days=9)}, False), ({"season_start": (6, 1), "season_end": (8, 31)}, False),
                       ({"days": frozenset({(day.weekday() + 4) % 7})}, False), ({"enabled": False}, False), ({"source": "solar"}, False),
                       ({"presence": "away"}, False), ({"presence": "home"}, True)):
        c.schedules = [ScheduleEntry(**{**every, **more})]
        assert c._refills(t0) is want and c._grid_refills(t0)[1] is want, more
    kept, c.schedules = c.adapters, [ScheduleEntry(**every)]
    for extra, modes, want in (({"control_enabled": False}, frozenset(Mode), False), ({}, frozenset({Mode.AUTO, Mode.HOLD}), False), ({}, frozenset(Mode), True)):
        c.adapters = [types.SimpleNamespace(config=DeviceConfig("a", "a", "x", Capabilities(5000, 3000, 3000, 10, modes), extra=extra))]
        c.goals = []
        assert c._refills(t0) is want, (extra, modes)
        c.goals, c.schedules = [goal], []
        assert c._refills(t0) is want, (extra, modes)
        c.goals, c.schedules = [], [ScheduleEntry(**every)]
    c.schedules = [ScheduleEntry(**{**every, "device_ids": frozenset({"gone"})})]
    assert c._refills(t0) is False
    c.adapters = kept
    # a goal that charges less for the coming sun does not buy it back either (#919): not without a forecast, nor beside one that does
    sunny = Goal("s", frozenset(), 90, time(7), use_forecast=True)
    c.schedules, c.ledger = [], Ledger({"2026-11-15": {"charged": 5.0, "grid": 4.0}})
    for goals, fc, want in (([sunny], {"2026-11-19": 9.0}, False), ([sunny], {}, True), ([sunny, goal], {"2026-11-19": 9.0}, True)):
        c.goals, c._forecast_by_day = goals, lambda now, fc=fc: fc
        assert c._refills(t0) is want, (goals, fc)
    c.goals, c.schedules = [Goal("g", frozenset(), 90, time(7), source="solar")], []
    for days, want in (({"2026-11-15": {"charged": 20.0, "grid": 2.0}}, False), ({"2026-11-15": {"charged": 2.0, "grid": 0.9}}, False),
                       ({"2026-11-15": {"charged": 20.0, "grid": 2.0, "bought": 0.5}}, False),
                       ({"2026-11-01": {"charged": 5.0, "grid": 5.0}}, False), ({"2026-11-18": {"charged": 5.0, "bought": 0.4}}, True), ({}, False)):
        c.ledger = Ledger(days)
        assert c._refills(t0) is want, days
    lg = Ledger()
    lg.add("2026-11-18", "a", 4.0, 0.5, 0.0, 0.0, 0.1, 0.0, 4.0)
    assert lg.days["2026-11-18"]["grid"] == 2.0 and lg.refilled("2026-11-18")


def test_the_day_plan_leaves_the_reserve_out_of_what_it_plans_with():
    """#710: energy below a dull day's, frost or backup reserve is never discharged, so it is not there to plan with."""
    from datetime import datetime, timedelta, timezone
    from hp.core.rates import RateTable, Slot
    t0 = datetime(2026, 11, 18, 16, 0, tzinfo=timezone.utc)
    c = bare()
    caps = Capabilities(10000, 3000, 3000, 10)
    c.adapters = [types.SimpleNamespace(config=types.SimpleNamespace(device_id="a", caps=caps, extra={}))]
    c.settings = types.SimpleNamespace(export_keep_pct=0, x1_export_limit_plan=False, hold_with_sun=False, rates_unit="main", wear_cost=None, engine=types.SimpleNamespace(
        export_discharge=False, hold_for_dearer=True, zero_import_device=None, export_limit_w=None))
    c._plan_horizon = lambda now: 24.0
    c.profile = types.SimpleNamespace(expected_wh=lambda t, h, **_k: 400.0 * h)
    table = RateTable([Slot(t0 + timedelta(hours=i), t0 + timedelta(hours=i + 1), 0.1 if i == 9 else 0.3) for i in range(12)])
    act = {"a": Actual(online=True, soc=60.0)}
    c.health = types.SimpleNamespace(overall=lambda did, last=None: 64.0)
    assert c._day_plan(table, t0, act).budget_wh == 4000, "80 % of what is stored comes out (#877)"
    assert abs(c._day_plan(table, t0, act).threshold - 0.1 / 0.64) < 1e-9, "and buying it back costs as much more (#880)"
    c.health = types.SimpleNamespace(overall=lambda did, last=None: None)
    assert c._day_plan(table, t0, act).budget_wh == 5000
    assert c._day_plan(table, t0, act, 40).budget_wh == 2000
    assert c._day_plan(table, t0, act, 80).budget_wh == 0
    assert c._day_plan(table, t0, {"a": Actual(online=True, soc=60.0, protected=True)}).budget_wh == 0, "calibrating: it gives nothing (#1051)"
    c.manager.kept["a"] = 20                                             # the battery's own reserve (#790)
    assert c._day_plan(table, t0, act).budget_wh == 4000 and c._day_plan(table, t0, act, 40).budget_wh == 2000


def test_the_plan_calendars_cheap_periods_begin_and_end_to_the_minute():
    """Cheap hours of 00:45-07:45 (#721): not 01:00-08:00; a priced peak hour typed across them is not cheap."""
    from datetime import datetime, time
    from zoneinfo import ZoneInfo
    from core.rates import RateTable
    c, lon = bare(), ZoneInfo("Europe/London")
    now = datetime(2026, 12, 1, 0, 10, tzinfo=lon)
    assert c._cheap_spans(now, 24) == []
    c._rates = lambda: RateTable([], None, None, time(0, 45), time(7, 45))
    got = c._cheap_spans(now, 24)
    assert got[0]["start"].startswith("2026-12-01T00:45") and got[-1]["end"].startswith("2026-12-01T07:45")
    assert all(a["end"] == b["start"] for a, b in zip(got, got[1:]))
    c._rates = lambda: RateTable([], 0.3, 0.1, time(0, 45), time(7, 45), dear=0.5, dear_windows=[(time(6, 10), time(9, 0))])
    assert c._cheap_spans(now, 24)[-1]["end"].startswith("2026-12-01T06:10")


def test_a_cold_battery_asked_to_heat_itself_is_watched():
    """#689: it charges or heats, and is asked on; it refuses, and the careful limits are back."""
    from core.cold import HeatWatch
    c = bare()
    c.heat_watch, said = HeatWatch(), []
    c._log = lambda did, msg: said.append(msg)
    st = coordinator.DeviceStatus()
    st.actual = Actual(online=True, soc=40, power_w=0.0, ac_w=-300.0)             # 300 W in, none of it charging: heating
    c._watch_heating("a", st, True, 0.0)
    c._watch_heating("a", st, True, 5000.0)
    assert c.heat_watch.allowed("a", 5000.0) and not said
    st.last_error = "the battery refused it"
    c._watch_heating("a", st, True, 5010.0)
    assert not c.heat_watch.allowed("a", 5011.0) and "did not heat it" in said[0]
    st.actual = None
    c._watch_heating("a", st, True, 9000.0)                                      # no reading: nothing to judge
    assert len(said) == 1


def test_two_batteries_on_one_solar_inverter_count_it_once():
    # #1005
    c = bare()
    c.manager.pv_seen = set()
    c.meters, c.meter_readings = [], {}

    def seen(driver):
        c.adapters = [types.SimpleNamespace(config=replace(eco_cfg(), device_id=d, extra={"driver": driver})) for d in ("a", "b")]
        return c._ext_solar({d: Actual(online=True, pv_ext_w=w) for d, w in (("a", 1500.0), ("b", 1480.0))})
    assert seen("anker_modbus") == 1500 and seen("sessy") == 2980


def test_quiet_hours_say_nothing_about_what_came_to_nothing(monkeypatch):
    """Raised and ended while quiet, also in the moment the quiet ends; or on the phone, gone and back: no message (#1056)."""
    from hp import coord_extras as cx
    from hp.core.alerts import Often

    c = object.__new__(Coord)
    c._often, c._quiet_held, c._quiet_sent, c._restored_sent, sent = Often(), {}, set(), set(), []
    quiet = [True]

    async def send(key, message, raised):
        sent.append((key, raised))
    monkeypatch.setattr(cx.dt_util, "utcnow", lambda: datetime(2026, 12, 1, tzinfo=timezone.utc), raising=False)
    c._phone_send, c._held_now = send, lambda key, now=None: quiet[0]

    async def run():
        await c._phone("tariffdrift", "prices moved", True)
        quiet[0] = False                                     # the quiet hours end; the same cycle finds it over
        await c._phone("tariffdrift", "prices moved", False)
        assert sent == [] and not c._quiet_held
        await c._phone("tariffdrift", "prices moved", True)
        quiet[0] = True
        await c._phone("tariffdrift", "prices moved", False)
        assert c._quiet_held == {"tariffdrift": ("prices moved", False)}
        await c._phone("tariffdrift", "prices moved", True)
        assert not c._quiet_held and sent == [("tariffdrift", True)], "still on the phone from before"
        await c._phone("tariffdrift", "prices moved", False)
        quiet[0] = False
        await c._flush_quiet(cx.dt_util.now())
        assert sent == [("tariffdrift", True), ("tariffdrift", False)]
        await c._phone("cross_day", "yesterday", True)       # one with no end: each is news, the newest is kept
        quiet[0] = True
        await c._phone("cross_day", "today", True)
        await c._phone("cross_day", "today, later", True)
        assert c._quiet_held == {"cross_day": ("today, later", True)}
    asyncio.run(run())


def test_a_solar_limit_that_shows_late_or_arrives_after_all_is_put_back(monkeypatch):
    """#1146: a command that failed may have arrived; a limit put back may still show; an older view may show the user's own."""
    from hp import coord_meters as CM
    from hp.core import curtail

    clock = [1e5]
    monkeypatch.setattr(CM, "_time", types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0]))

    class Inv:
        shown, real, fails, arrives = 600.0, 600.0, False, False

        async def limit_get(self):
            return self.shown, 30.0, 800.0

        async def limit_set(self, w):
            if not self.fails or self.arrives:
                self.real = w
            if self.fails:
                raise curtail.CurtailError("timed out")

    def make(inv, saved=None):
        c = bare()
        c.settings = types.SimpleNamespace(solar_curtail=True, divert_entity="", dry_run=False, engine=types.SimpleNamespace(export_limit_w=None))
        c.hass = types.SimpleNamespace(states=types.SimpleNamespace(get=lambda e: None))
        c._log = c._log_failure = lambda *a, **k: None
        c.meters = [({"meter_id": "m", "name": "M", "kind": "apsystems"}, inv)]
        c.meter_readings, c._limiters = {}, lambda: {"m": inv}
        c._snap = types.SimpleNamespace(devices={})
        c._curtail_grid = lambda: 200.0 - min(700.0, inv.real)
        c._init_curtail(saved or {})
        return c

    async def check(c, price, n=1, wait=30):
        c._export_price_now = lambda rates, now: price
        for _ in range(n):
            await c._curtail_solar(None, clock[0], None)
            clock[0] += wait

    def dumped(c):
        return {"curtail": c.curtail_dump(), "curtail_sent": c.curtail_sent_dump(), "curtail_maybe": c.curtail_maybe_dump()}

    async def go():
        # timed out, but it had arrived: known as HomePower's when it shows, also after a restart
        for restart in (False, True):
            inv = Inv()
            inv.fails = inv.arrives = True
            c = make(inv)
            await check(c, -5.0, 2)
            assert inv.real == 200 and not c.curtail_held and c.curtail_maybe_dump()["m"]["base"] == 600
            inv.fails, inv.shown = False, 200.0
            if restart:
                c = make(inv, dumped(c))
            await check(c, 5.0)
            assert inv.real == 600 and not c.curtail_held

        # put back before it showed, then cut again while it shows: the user's own limit is still 600
        inv = Inv()
        c = make(inv)
        await check(c, -5.0, 2)
        await check(c, 5.0)
        assert inv.real == 600 and c.curtail_maybe_dump()["m"]["back"]
        inv.shown = 200.0
        await check(c, -5.0, 3)
        assert inv.real == 600 and not c.curtail_held                   # (waits for it)
        inv.shown = 600.0
        await check(c, -5.0, 2)
        assert c.curtail_held["m"].base == 600 and inv.real == 200
        # an older view of the user's own limit just after it had shown is no change of theirs
        inv.shown = 200.0
        await check(c, -5.0)
        inv.shown = 600.0
        await check(c, -5.0)
        assert c.curtail_held["m"].base == 600
        clock[0] += 400                                                 # still so much later: it is
        await check(c, -5.0)
        assert not c.curtail_held

        # put back as HomePower stopped, before it showed; one that never goes away is put back again
        inv = Inv()
        c = make(inv)
        await check(c, -5.0, 2)
        await c.release_curtail()
        assert inv.real == 600
        c = make(inv, dumped(c))
        inv.shown = inv.real = 200.0                                    # (the put-back was lost)
        await check(c, 5.0, 2)
        assert inv.real == 200
        clock[0] += 400
        await check(c, 5.0)
        assert inv.real == 600 and not c.curtail_maybe_dump()

        c = make(inv, {"curtail_maybe": {"m": {"base": 1}, "gone": {"base": 600, "set_to": 200}, 3: 4}})      # damaged, and a meter that is gone
        assert list(c.curtail_maybe_dump()) == ["gone"]
        await check(c, 5.0)
        assert not c.curtail_maybe_dump()
    asyncio.run(go())


def test_keeping_energy_for_dearer_hours_counts_the_solar_forecast_in_when_asked():
    """#1188: on a sunny morning nothing is kept for the evening that the sun brings back; only with the option and a forecast."""
    from hp.core.energy import Ledger
    from datetime import time
    from hp.core.goals import Goal
    from hp.core.models import Mode
    from hp.core.rates import RateTable, Slot
    t0 = datetime(2026, 6, 10, 8, 0, tzinfo=timezone.utc)
    c = bare()
    c.manager.pv_seen = set()
    caps = Capabilities(10000, 3000, 3000, 10, frozenset(Mode), True)
    c.adapters = [types.SimpleNamespace(config=types.SimpleNamespace(device_id="a", caps=caps, extra={"solar": "yes"}))]
    engine = types.SimpleNamespace(export_discharge=False, hold_for_dearer=True, zero_import_device=None, export_limit_w=None)
    c.settings = types.SimpleNamespace(export_keep_pct=0, x1_export_limit_plan=False, rates_unit="main", wear_cost=None, event_charge_pct=0,
                                       hold_with_sun=True, forecast_use_pct=100, engine=engine)
    c.profile = types.SimpleNamespace(expected_wh=lambda t, h, **_k: 1000.0 * h)
    c.health = types.SimpleNamespace(overall=lambda did, last=None: None)
    c.goals, c.schedules, c.ledger, c._exp_table, c.solar_room = [], [], Ledger(), None, {}
    c._export_price_now = lambda rates, t: 0.1
    table = RateTable([Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * i + 30), 0.05 if i == 38 else 0.4 if 18 <= i < 24 else 0.2)
                       for i in range(48)])
    act = {"a": Actual(online=True, soc=40.0)}
    c.solar_hours, days = {}, {}
    c._forecast_by_day = lambda now: days
    c._sun = lambda day: (datetime(day.year, day.month, day.day, 5, tzinfo=timezone.utc), datetime(day.year, day.month, day.day, 21, tzinfo=timezone.utc))
    assert c._sun_ahead(t0) is None and c._day_plan(table, t0, act).hold_now, "no forecast: by the prices alone"
    days["2026-06-10"] = 30.0
    assert abs(c._sun_ahead(t0)(t0.replace(hour=0), 24.0) - 30000) < 1e-6
    assert not c._day_plan(table, t0, act).hold_now
    c.settings.hold_with_sun = False
    assert c._day_plan(table, t0, act).hold_now
    c.settings.hold_with_sun = True
    c.solar_hours = {"2026-06-10": [0.05] * 24}                                  # the hourly forecast is used where there is one
    assert abs(c._sun_ahead(t0)(t0, 1.0) - 50) < 1e-6 and c._day_plan(table, t0, act).hold_now
    c.settings.forecast_use_pct = 50
    assert abs(c._sun_ahead(t0)(t0, 1.0) - 25) < 1e-6
    c.settings.forecast_use_pct, c.solar_hours = 100, {}
    # with paid export the selling stays as planned: only a hold is given up
    c.settings.hold_with_sun, engine.export_discharge = False, True
    was = c._day_plan(table, t0, act)
    c.settings.hold_with_sun = True
    new = c._day_plan(table, t0, act)
    assert was.hold_now and not new.hold_now and [s.export_wh for s in was.slots] == [s.export_wh for s in new.slots]
    # what the grid does beside the sun
    goal, sunny = Goal("g", frozenset(), 90, time(7)), Goal("s", frozenset(), 90, time(7), use_forecast=True)
    room = {"batteries": {"a": {"ceiling": 60}}}
    for goals, ceilings, want in (([], {}, "none"), ([goal], {}, "grid"), ([goal], room, "rest"), ([sunny], {}, "rest")):
        c.goals, c.solar_room = goals, ceilings
        assert c._sun_refill(t0) == want, (goals, ceilings)


def test_a_price_list_is_read_again_only_when_it_may_have_changed(monkeypatch):
    from datetime import datetime, timezone
    from hp import coord_prices
    from hp.core.rates import RateTable, Slot
    clock, reads, real = [1000.0], [], coord_prices.parse_rates
    monkeypatch.setattr(coord_prices, "_time", types.SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(coord_prices, "parse_rates", lambda *a: reads.append(1) or real(*a))
    parsed = coordinator.HomePowerCoordinator._parsed
    rows = [{"start": "2026-11-18T00:00:00+00:00", "end": "2026-11-18T00:30:00+00:00", "value": 0.1}]
    st, me = types.SimpleNamespace(state="0.1", attributes={"rates": rows}), types.SimpleNamespace()
    first = parsed(me, "sensor.a", st)
    first.clear()                                             # what is handed out is the caller's own
    assert [x.price for x in parsed(me, "sensor.a", st)] == [0.1] and len(reads) == 1
    rows[0]["value"] = 0.2                                    # changed in place: seen within a minute
    clock[0] += coord_prices.PARSED_FOR_S
    assert [x.price for x in parsed(me, "sensor.a", st)] == [0.2] and len(reads) == 2
    st = types.SimpleNamespace(state="0.1", attributes={"rates": [{**rows[0], "value": 0.3}]})      # a new state: at once
    assert [x.price for x in parsed(me, "sensor.a", st)] == [0.3] and len(reads) == 3
    assert parsed(me, "sensor.b", types.SimpleNamespace(state="1", attributes={})) == []
    assert [x.price for x in parsed(me, "sensor.a", st)] == [0.3] and len(reads) == 4

    # and the unit is worked out once for a table, again when the sensor says another one
    asked, real_unit = [], coord_prices.unit_of
    monkeypatch.setattr(coord_prices, "unit_of", lambda *a: asked.append(1) or real_unit(*a))
    states = {"sensor.a": types.SimpleNamespace(state="0.1", attributes={})}
    me = types.SimpleNamespace(settings=types.SimpleNamespace(rates_unit="auto", export_price=None, export_rates_entity=""),
                               _rates_entity=lambda: "sensor.a", hass=types.SimpleNamespace(states=states))
    t0 = datetime(2026, 11, 18, tzinfo=timezone.utc)
    table, unit = RateTable([Slot(t0, t0.replace(hour=1), 0.1)]), coordinator.HomePowerCoordinator._unit
    assert unit(me, table) == unit(me, table) == "main" and len(asked) == 1
    states["sensor.a"] = types.SimpleNamespace(state="10", attributes={"unit_of_measurement": "p/kWh"})
    assert unit(me, table) == "pence" and len(asked) == 2
    assert unit(me, RateTable(table.slots)) == "pence" and unit(me, None) == "pence" and len(asked) == 4


def test_a_month_that_is_over_is_reported_once_a_day(monkeypatch):
    from datetime import datetime
    from hp import coord_alerts
    from hp.core import monthly
    asked, real = [], monthly.month_report
    monkeypatch.setattr(monthly, "month_report", lambda m, *a: asked.append(m) or real(m, *a))
    days = {f"2026-{m:02d}-05": {"value": 2.0, "cost": 1.0, "discharged": 3.0} for m in (9, 10, 11)}
    co2 = {"2026-10": 7.0}
    me = types.SimpleNamespace(adapters=[], ledger=types.SimpleNamespace(days=days), daily=types.SimpleNamespace(days={}),
                               settings=types.SimpleNamespace(currency="£"), month_archive=types.SimpleNamespace(months={}), carbon_month_kg=co2.get)
    def reports(day):
        return coord_alerts.AlertsMixin.monthly_reports(me, datetime(2026, 11, day, 12))
    days["2027-11-05"] = dict(days["2026-11-05"])       # written while the clock was a year ahead: no month of its own yet
    first = reports(6)
    assert [r["month"] for r in first] == ["2026-11", "2026-10", "2026-09"] == asked and first[1]["co2_kg"] == 7.0
    asked.clear()
    co2.clear()                                         # (the CO2 report switched off: not left in what was kept)
    days["2026-11-05"]["value"] = 5.0
    again = reports(6)
    assert asked == ["2026-11"] and again[0]["saved"] == 4.0 and "co2_kg" not in again[1]
    asked.clear()
    me.month_archive.months["2026-10"] = {"days": 1}    # its kept report is another one now
    reports(6)
    assert asked == ["2026-11", "2026-10"]
    asked.clear()
    me.settings.currency = "€"
    assert "€" in reports(6)[2]["text"] and len(asked) == 3
    asked.clear()
    reports(7)
    assert len(asked) == 3


def _priced(monkeypatch, unit, typed, scale=1.0, listed=True, export=None, now=0.28, **more):
    """A coordinator's prices with a rates sensor (7p from 00:30 to 05:30, else 28p; `unit`, figures x `scale`) and typed ones:
    (now, cheap now, 26 hours on, export, wear), in pounds."""
    from datetime import datetime, timedelta, timezone
    from hp.coord_prices import PricesMixin
    noon = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
    dt = PricesMixin._base_rates.__globals__["dt_util"]
    attrs = {"unit_of_measurement": unit} if unit else {}
    if listed:
        attrs["rates"] = [{"start": (noon + timedelta(minutes=30 * i - 720)).isoformat(), "value_inc_vat": (0.07 if 1 <= i < 11 else 0.28) * scale}
                          for i in range(48)]
    states = {"sensor.in": types.SimpleNamespace(state=str(now * scale), attributes=attrs)}
    if export:
        states["sensor.out"] = types.SimpleNamespace(state="unknown", attributes={"unit_of_measurement": export})
    me = PricesMixin.__new__(PricesMixin)
    me.hass, me.manager = types.SimpleNamespace(states=states), types.SimpleNamespace(anker=None)
    me.tariff_bands = me._tariff = me._tariff_key = me._exp_table = None
    me._price_lists, me._prices_seen, me._dispatch_last, me._event_seen = {}, {}, ("", []), {}
    from hp.core.settings import build
    me.settings = build({"rates_entity": "sensor.in", "export_rates_entity": "sensor.out" if export else "", "offpeak_start": "00:30",
                         "offpeak_end": "05:30", **dict(zip(("price_peak", "price_offpeak", "export_price", "wear_cost"), typed)), **more})
    monkeypatch.setattr(dt, "now", lambda tz=None: noon)
    monkeypatch.setattr(dt, "utcnow", lambda: noon, raising=False)
    r = me._base_rates()
    p = me._price_now(r, noon)
    return tuple(x if x is None or isinstance(x, bool) else round(x, 5) for x in (
        p, me._is_cheap(r, noon, p), me._price_now(r, noon + timedelta(hours=26)), me._export_price_now(r, noon), me._wear(r)))


def test_prices_typed_in_another_unit_than_the_sensors_are_read_in_their_own(monkeypatch):
    def priced(*a, **k):
        return _priced(monkeypatch, *a, **k)
    pence, pounds, right = (28, 7, 15, 2), (0.28, 0.07, 0.15, 0.02), (0.28, False, 0.28, 0.15, 0.02)
    for listed in (True, False):
        for unit, scale in (("GBP/kWh", 1.0), ("p/kWh", 100.0), ("GBP/MWh", 1000.0)):
            for typed in (pence, pounds):
                assert priced(unit, typed, scale, listed) == right, (unit, typed, listed)
    # a sensor that names no unit: its own list tells, whatever is typed beside it
    for typed in (pence, pounds):
        assert priced(None, typed, 1.0) == right and priced(None, typed, 100.0) == right, typed
    assert priced(None, pounds, 100.0, listed=False) == right
    # ... or the export sensor's unit
    assert priced(None, pence, 1.0, listed=False, export="GBP/kWh") == right
    # only an export price typed; nothing typed
    assert priced("GBP/kWh", (None, None, 15)) == (0.28, False, None, 0.15, 0.0)
    assert priced("GBP/kWh", ()) == (0.28, False, None, None, 0.0)
    # only the wear typed: a few pence, never £2 a kWh, nor a fiftieth of a penny
    for unit, scale in (("GBP/kWh", 1.0), ("p/kWh", 100.0)):
        for wear in (2, 0.02):
            assert priced(unit, (None, None, None, wear), scale)[4] == 0.02, (unit, wear)
    assert priced("p/kWh", (None, None, None, 0.5), 100.0)[4] == 0.005 and priced("HUF/kWh", (None, None, None, 5), 100.0)[4] == 5.0
    # where a kWh costs 5 or more of the main unit, a typed 36 is that; so is a plain 4.1 anywhere
    assert priced("HUF/kWh", (36, 20, 15, 2), 100.0) == (28.0, False, 36.0, 15.0, 2.0)
    assert priced("GBP/kWh", (4.1, 2))[2] == 4.1
    # Settings > Rates are in: as chosen, for all of them
    assert priced("GBP/kWh", pounds, rates_unit="main") == right and priced("p/kWh", pence, 100.0, rates_unit="pence") == right


def test_the_currency_chosen_tells_when_the_sensor_is_not_there_to():
    from hp.coord_prices import typed_scale
    s = types.SimpleNamespace(price_peak=36, export_rates_entity="", currency="Ft")
    me = types.SimpleNamespace(settings=s, _rates_entity=lambda: "sensor.in", hass=types.SimpleNamespace(states={}),
                               _prices_seen={"sensor.in": ([], "main")})
    assert typed_scale(me, []) == 1.0           # (gone, its last prices in main units: forints here)
    s.currency = "£"
    assert typed_scale(me, []) == 0.01


def test_an_export_sensor_that_names_no_unit_beside_an_import_sensor_that_does():
    from datetime import datetime, timedelta, timezone
    from hp.core.rates import RateTable, Slot
    t0 = datetime(2026, 11, 18, tzinfo=timezone.utc)

    def day(price, n=48):
        return RateTable([Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * i + 30), price) for i in range(n)])

    def sells(unit, imp, out):
        c = bare()
        c.settings = types.SimpleNamespace(rates_unit="auto", export_rates_entity="sensor.out", export_price=None, currency="£")
        c._rates_entity = lambda: "sensor.in"
        c.hass = types.SimpleNamespace(states={"sensor.in": types.SimpleNamespace(state="1", attributes={"unit_of_measurement": unit})})
        c._exp_table = out
        return c._export_price_now(day(imp), t0)
    assert sells("GBP/kWh", 0.28, day(15.0)) == sells("GBP/kWh", 0.28, day(15.0, 1)) == 0.15
    assert sells("p/kWh", 28.0, day(0.15)) == sells("p/kWh", 28.0, day(15.0)) == sells("GBP/kWh", 0.28, day(0.15)) == 0.15
    assert sells("p/kWh", 28.0, day(0.5, 1)) == 0.005           # half a penny for this half-hour, for all one price can tell


def test_only_what_a_battery_was_told_teaches_its_charging_rate():
    """#1238: one that is only read, paused or in a test run charges as it likes (from its panels, say): that is no rate."""
    from hp.core.reconcile import Decision
    c = bare()
    eco = types.SimpleNamespace(config=DeviceConfig("e", "E", "x", Capabilities(5000, 3000, 0, 10, frozenset({Mode.AUTO, Mode.CHARGE, Mode.HOLD}), False)))
    st = coordinator.DeviceStatus(desired=Desired(Mode.CHARGE), reason="goal 'g'", actual=Actual(online=True, soc=40, power_w=900))
    c._snap.devices["e"] = st
    for decision, dry in ((None, False), (Decision.APPLY, True), (Decision.SKIP_PROTECTED, False)):
        st.decision, c.settings = decision, types.SimpleNamespace(dry_run=dry)
        for _ in range(10):
            c._learn_rates([eco])
        assert "e" not in c.rate_learner.rates, (decision, dry, c.rate_learner.rates)
    st.decision, st.actual, c.settings = Decision.OK, Actual(online=True, soc=40, power_w=2800), types.SimpleNamespace(dry_run=False)
    for _ in range(10):
        c._learn_rates([eco])
    assert c.rate_learner.rates["e"] == 2800


def test_what_a_battery_takes_from_its_own_panels_is_never_booked_as_bought():
    """#1239: neither one that was only going to be told to charge, nor the panels' part of one that was."""
    from hp.core.energy import Ledger
    from hp.core.reconcile import Decision

    def share(decision, power, pv, grid, other=None, dry=False, at_export=None):
        c = bare()
        c.ledger, c.meter, c._paid_per_kwh = Ledger(), types.SimpleNamespace(totals={}), {}
        c.settings = types.SimpleNamespace(dry_run=dry, solar_at_export=bool(at_export))
        c.adapters = [types.SimpleNamespace(config=DeviceConfig(d, d, "x", Capabilities(5000, 3000, 3000))) for d in "ab"]
        c._unit, c._price_now, c._export_price_now, c._cheapest_price = (lambda r: "main"), (lambda r, n: 1.0), (lambda r, n: 0.0), (lambda r, n: 0.1)
        acts = {"a": Actual(online=True, soc=50, power_w=power, pv_w=pv)}
        c._snap.devices["a"] = coordinator.DeviceStatus(desired=Desired(Mode.CHARGE, 3000), reason="goal 'g'", actual=acts["a"], decision=decision)
        if other is not None:
            acts["b"] = Actual(online=True, soc=50, power_w=other, pv_w=0)
        if at_export is not None:         # what half a kWh of solar put in is counted at, with export at 0.2
            c._export_price_now = lambda r, n: 0.2
            c._account_savings(datetime(2026, 6, 1, 12, tzinfo=timezone.utc), {"a": replace(acts["a"], soc=0)}, grid, None, {})
            c._account_savings(datetime(2026, 6, 1, 12, tzinfo=timezone.utc), {"a": replace(acts["a"], soc=10)}, grid, None, {"a": (0.5, 0.0)})
            return round(c.ledger.stores["a"][0] * c.ledger.stores["a"][1], 6)
        c._account_savings(datetime(2026, 6, 1, 12, tzinfo=timezone.utc), acts, grid, None, {})
        return [round(c._paid_per_kwh[d], 3) for d in acts]          # (at a price of 1: the part bought)
    assert share(Decision.OK, 2000, None, 2500) == [1.0]             # told to: bought
    assert share(Decision.OK, 2000, 0, -500) == [1.0]                # (whatever the house's solar does meanwhile)
    assert share(None, 900, 900, 0, at_export=False) == 0.0 and share(None, 900, 900, 0, at_export=True) == 0.1      # free, or not sold (#1304)
    assert share(None, 900, 900, 300) == [0.0]                       # monitor-only, on its own panels: free, whatever the house buys
    assert share(Decision.APPLY, 900, 900, 300, dry=True) == [0.0]
    assert share(Decision.SKIP_PROTECTED, 900, 900, 300) == [0.0]
    assert share(None, 2000, 0, 1000) == [0.5]                       # by itself, from the grid: judged from the grid reading
    assert share(Decision.OK, 3000, 2000, 1500) == [round(1 / 3, 3)]      # told to, and its panels give two thirds of it
    assert share(Decision.OK, 1500, 2000, 0) == [0.0]
    assert share(Decision.OK, 0, None, 500) == [1.0] == share(Decision.OK, None, None, 500) and share(None, 0, None, 500) == [0.0]
    assert share(Decision.OK, 3000, 2000, 2000, other=1000) == [round(1 / 3, 3), 1.0]     # and the rest of the import is the other's


def test_the_grids_counter_back_from_a_moment_away_counts_nothing_twice():
    """#1307: what it counted while away comes in when it is back, unless another source counted the grid meanwhile."""
    from hp.core.energy import EnergyMeter
    from hp.core.meter import MeterReader

    def run(own_meter, fallback):
        c = bare()
        c.meter, c._meter, c._counts, reader = EnergyMeter(), MeterReader(), {}, MeterReader()
        cfg = {"meter_id": "m", "channels": [{"key": "g", "role": "grid"}, {"key": "s", "role": "solar"}]}
        c.meters = [(cfg, types.SimpleNamespace(reader=reader)), ({"meter_id": "n", "channels": []}, types.SimpleNamespace())] if own_meter else []
        total = 0.0
        for t, count, power in ((0, 5.0, 0.0), (10, 5.1, 0.0), (20, None, 0.3), (30, 5.5, 0.0)):
            state = "unavailable" if count is None else str(count)
            away = count is None
            c.grid_source_key = ("glow" if fallback else "") if away else "meter.m" if own_meter else "sensor"
            c._grid_counter = 0 if away or own_meter else 1
            if own_meter:
                reader.read("m:g", state, "kWh", float(t)), reader.read("m:s", state, "kWh", float(t))
                up = reader.take_kwh("m:g")
                c._counts = {} if up is None else {"m": ({"grid": (up, 0.0)}, {})}
            else:
                c._meter.read("imp", state, "kWh", float(t))
            total += c._grid_counted(power if fallback else 0.0, 0.0)[0]
        reader.read("m:s", "5.5", "kWh", 40.0)
        return round(total, 3), round(reader.take_kwh("m:s") or 0.0, 3)
    assert run(False, False)[0] == 0.5 and run(False, True)[0] == 0.4         # 0.1, then 0.4 on its return, or the other's 0.3
    assert run(True, False) == (0.5, 0.5) and run(True, True) == (0.4, 0.5)   # (the solar beside it is counted nowhere else)


def test_a_forecast_sensor_not_refreshed_since_midnight_speaks_of_the_day_before():
    """#1345: Forecast.Solar's sensors are refreshed once an hour: at 00:30 "today" was yesterday's forecast, and was kept as today's."""
    C, day = coordinator.HomePowerCoordinator, lambda d: f"2026-11-{d:02d}"
    at = lambda d, h, m=30: datetime(2026, 11, d, h, m, tzinfo=timezone.utc)
    states = {}

    def given(now, kwh, refreshed, attr="last_reported"):
        states.update({k: types.SimpleNamespace(**{"state": str(v), "attributes": {"unit_of_measurement": "kWh"}, attr: refreshed}) for k, v in kwh.items()})
        return C._forecast_as_given(me, now)
    me = types.SimpleNamespace(manager=types.SimpleNamespace(forecast_days={}), hass=types.SimpleNamespace(states=types.SimpleNamespace(get=states.get)),
                               settings=types.SimpleNamespace(forecast_entity=""), _forecast_entities=lambda: {"today": ["t"], "tomorrow": ["m"]})
    for name in ("_kwh", "_forecast_kwh", "_since_midnight"):
        setattr(me, name, types.MethodType(getattr(C, name), me))
    assert given(at(10, 23), {"t": 3, "m": 9}, at(10, 22)) == {day(10): 3.0, day(11): 9.0}
    assert given(at(11, 0), {"t": 3, "m": 9}, at(10, 23)) == {day(11): 9.0}                  # (not 3: and nothing is known of the 12th yet)
    assert given(at(11, 1), {"t": 8, "m": 5}, at(11, 1, 5), "last_updated") == {day(11): 8.0, day(12): 5.0}
    assert given(at(12, 2), {"t": 8, "m": 5}, at(11, 23), "last_updated") == {day(12): 5.0}
    assert given(at(12, 3), {"t": 4, "m": 6}, at(11, 23)) == {day(12): 4.0, day(13): 6.0}      # one that is never refreshed at night: as it stands
    me._forecast_entities, me.settings.forecast_entity = (lambda: {"today": [], "tomorrow": []}), "m"
    me.manager.forecast_days.clear()
    assert given(at(20, 0), {"m": 7}, at(19, 23)) == {day(20): 7.0}                            # the sensor chosen in Settings, which is "tomorrow"
    assert given(at(20, 1), {"m": 2}, at(20, 1, 0)) == {day(20): 7.0, day(21): 2.0}


def test_an_order_its_own_reading_does_not_show_yet():
    """(#1352)"""
    st = types.SimpleNamespace(last_apply=100.0, last_applied=Desired(Mode.DISCHARGE, 800))
    c = types.SimpleNamespace(_snap=types.SimpleNamespace(devices={"a": st}))
    told = lambda at: Coord._told_since(c, "a", at)  # noqa: E731
    assert told(90.0) == told(40.0) == 800 and told(100.5) is None       # read after it: shown already
    assert told(129.0 - coordinator.OBEYS_IN_S) == 800 and told(131.0 - coordinator.OBEYS_IN_S) is None      # as it is asked for what is still on its way (#1384)
    assert told(39.0) is None                                            # a battery that says nothing for so long is not waited for
    st.last_applied = Desired(Mode.CHARGE, 700)
    assert told(90.0) == -700
    st.last_applied = Desired(Mode.HOLD)
    assert told(90.0) == 0
    st.last_applied = Desired(Mode.AUTO, 800)
    assert told(90.0) is None
    st.last_applied = Desired(Mode.CHARGE)
    assert told(90.0) is None
    st.last_applied = None
    assert told(90.0) is None and Coord._told_since(c, "gone", 90.0) is None


def test_which_limits_are_exceeded_now():
    """(#1402)"""
    def over(grid, *powers, fresh=True, online=True, **limits):
        world = World(now=datetime(2026, 12, 20, 12), grid_w=grid, grid_fresh=fresh, settings=Settings(**limits),
                      devices=[DevIn(eco_cfg(True), Actual(online=online, power_w=p)) for p in powers])
        return [n for n, x in zip(("import", "export", "charge", "discharge"), Coord._over_limits(world)) if x]
    every = {"import_limit_w": 5000, "export_limit_w": 3000, "charge_cap_w": 2000, "discharge_cap_w": 1000}
    assert over(9999, 9999, -9999) == over(-9999, 9999, -9999) == []                 # none set
    assert over(5001, **every) == ["import"] and over(5000, **every) == [] and over(-3001, **every) == ["export"] and over(-3000, **every) == []
    assert over(5001, fresh=False, **every) == over(None, **every) == []
    assert over(0, 1500, 501, -400, **every) == ["charge"] and over(0, 1500, 500, None, **every) == []
    assert over(0, -600, -401, 300, **every) == ["discharge"] and over(0, -600, -400, **every) == []
    assert over(0, 3000, -3000, online=False, **every) == []


def test_what_a_limit_lowered_waits_where_every_power_wears_the_battery():
    """A Sunsynk keeps every power it is sent in its settings memory: lowered at once, and once that has come often in an hour raised after
    ten minutes, or for what cannot wait (#1390)."""
    c, st = bare(), types.SimpleNamespace(last_applied=Desired(Mode.DISCHARGE, 3000), last_apply=0.0, reason="paid export: x")
    c._lowered_at = {}

    def sent(w, mono, reason="paid export: x", grid=0.0, event=False, shaving=False):
        st.reason = reason
        world = types.SimpleNamespace(grid_w=grid, grid_event=event, settings=types.SimpleNamespace(peak_shaving=shaving, import_limit_w=4000))
        return Coord._sparing(c, "a", st, Desired(Mode.DISCHARGE, w, 20), world, mono)
    assert sent(4000, 50.0).power_w == 4000                                 # never lowered: no wait
    for k in range(7):
        assert sent(4000, 99.0).power_w == 4000                             # (nor a few times in the hour)
        assert all(sent(1000, 94.0 + k).power_w == 1000 for _ in range(9))  # (wanted, and not sent yet, it does not count, #1421)
        c._lowered_at["a"] = [*c._lowered_at.get("a", []), 94.0 + k]        # (as _apply_and_verify does)
    st.last_applied = Desired(Mode.DISCHARGE, 1000)
    assert sent(3000, 690.0) == sent(3000, 695.0) == Desired(Mode.DISCHARGE, 1000, 20) and sent(3000, 700.0).power_w == 3000
    assert sent(3000, 200.0, "manual override").power_w == sent(3000, 200.0, "peak shaving").power_w == sent(3000, 200.0, event=True).power_w == 3000
    assert sent(3000, 200.0, grid=4500.0, shaving=True).power_w == 3000 and sent(3000, 200.0, grid=4500.0).power_w == sent(3000, 200.0, grid=3900.0, shaving=True).power_w == 1000
    st.last_applied = Desired(Mode.CHARGE, 1000)
    assert sent(3000, 200.0).power_w == 3000                                # another order altogether
    # a little more is not worth a write until ten minutes after the last order (#1400)
    c._lowered_at, st.last_applied, st.last_apply = {}, Desired(Mode.DISCHARGE, 4000), 1000.0
    assert sent(4599, 1599.0) == Desired(Mode.DISCHARGE, 4000, 20) and sent(4599, 1600.0).power_w == 4599 and sent(4600, 1001.0).power_w == 4600
    assert sent(3990, 1001.0).power_w == 3990 and sent(4599, 1001.0, "manual override").power_w == sent(4599, 1001.0, event=True).power_w == 4599
    assert sent(None, 1001.0).power_w is None                               # as much as it can
    st.last_apply = None                                                    # (not sent since the start)
    assert sent(4599, 1001.0).power_w == 4599


@pytest.mark.parametrize("driver, told_its_watts, counts", [("ecoflow_stream", False, True), ("sunsynk", True, True), ("victron", True, False)])
def test_whose_holds_are_kept_once_they_come_and_go(driver, told_its_watts, counts):
    """Where commands are counted and few are left, or each wears the battery and there were many in the hour (#1387, #1390, #1391)."""
    cfg = replace(eco_cfg(told_its_watts), extra={"driver": driver})
    c, a = bare(), types.SimpleNamespace(config=cfg)
    c._own_held, c._own_hold_starts = {}, {}
    hold, none = types.SimpleNamespace(wants={"e": Desired(Mode.HOLD)}, reasons={"e": "held: x"}), types.SimpleNamespace(wants={}, reasons={})
    day = f"{coordinator.dt_util.now():%Y-%m-%d}"
    for used, first, lasts in ((0, 7, 0), (59, 7, 0), (60, 2, 120), (120, 2, 600), (134, 2, 600), (135, 2, 3600)):
        if driver == "sunsynk":
            first, lasts = 7, 600                       # (the seventh within an hour)
        c.budget._n["e"], c._own_hold_starts, c._own_held, seen = (day, used), {}, {}, []
        for k in range(8):
            Coord._note_own_holds(c, hold, 100.0 * k)
            seen.append(Coord._flaps(c, a, 100.0 * k))
            Coord._note_own_holds(c, none, 100.0 * k + 50)
        assert seen == [counts and lasts > 0 and k + 1 >= first for k in range(8)], (used, seen)
        assert Coord._flaps(c, a, 700.0 + max(0, lasts - 1)) is (counts and lasts > 0) and not Coord._flaps(c, a, 700.0 + lasts), used
    for used, gap in ((125, 1200.0), (140, 4200.0)):    # so long after the one before, it is not in turn any more
        c.budget._n["e"] = (day, used)
        for late, kept in ((0, counts), (10, False)):
            c._own_hold_starts["e"] = [-gap - late - 30 * k for k in range(8, -1, -1)] + [0.0]
            assert Coord._flaps(c, a, 10.0) is (kept and (driver != "sunsynk" or gap == 1200.0)), (used, late)
