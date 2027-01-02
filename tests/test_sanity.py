"""Stuck-charge watch, grid sign check, cycling economics, fixed-rate planning."""
from datetime import datetime, timedelta, timezone

from hp.core.planner import Need, plan_charge
from hp.core.rates import Slot
from hp.core.sanity import ChargeWatch, HoldWatch, cycling_margin, grid_sign_mismatch


def test_charge_watch_flags_a_battery_that_never_starts():
    w = ChargeWatch(after_s=600)
    assert not w.stuck("a", True, 40, 0, 80, 0)
    assert not w.stuck("a", True, 40, 5, 80, 300)
    assert w.stuck("a", True, 40, 5, 80, 700)                  # 11 minutes, nothing happened


def test_charge_watch_is_quiet_when_charging_or_done_or_not_asked():
    w = ChargeWatch(after_s=600)
    w.stuck("a", True, 40, 0, 80, 0)
    assert not w.stuck("a", True, 41, 0, 80, 700)               # the level rose: charging, whatever the power says
    assert not w.stuck("a", True, 41, 900, 80, 1800)            # drawing power
    assert not w.stuck("a", True, 79.5, 0, 80, 3000)            # at its target
    assert not w.stuck("a", False, 41, 0, 80, 5000)             # not being asked to charge


def test_hold_watch_flags_a_battery_that_goes_on_discharging():
    """#1196: a Hold that landed in the wrong place (#1189) was not reported at all."""
    w = HoldWatch(after_s=600)
    assert not w.leaking("a", True, 60, -800, None, 0)
    assert not w.leaking("a", True, 56, -800, None, 500)                  # not for long yet
    assert not w.leaking("a", True, 57.5, -800, None, 700)                # nor by much
    assert w.leaking("a", True, 56, -800, None, 800)
    for case in ((False, 50, -800, None), (True, None, -800, None), (True, 50, None, None), (True, 50, -99, None), (True, 50, 700, None),
                 (True, 50, -800, 750)):                                  # not held, not known, idle, charging, its own sockets
        assert not w.leaking("a", *case, 900) and w._since == {}
        w.leaking("a", True, 60, -800, 0, 0)
    w.forget("a")
    assert not w.leaking("a", True, 50, -800, None, 5000)


def test_grid_sign_mismatch():
    assert grid_sign_mismatch(800, -700)
    assert grid_sign_mismatch(-900, 600)
    assert not grid_sign_mismatch(800, 700)
    assert not grid_sign_mismatch(100, -90)                     # near zero: signs mean nothing
    assert not grid_sign_mismatch(None, -700) and not grid_sign_mismatch(800, None)


def test_cycling_margin_uses_the_batterys_own_efficiency():
    good = cycling_margin(0.10, 0.30, 0.90)
    assert good["worth_it"] and good["net_per_kwh"] == 0.17 and good["break_even_price"] == 0.1111
    bad = cycling_margin(0.25, 0.28, 0.85)
    assert not bad["worth_it"] and bad["net_per_kwh"] < 0          # a small price gap does not cover the loss


def _slots(n, price):
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    return [Slot(t0 + timedelta(minutes=30 * i), t0 + timedelta(minutes=30 * (i + 1)), price) for i in range(n)]


def test_fixed_rate_battery_gets_whole_slots_at_its_own_rate():
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    needs = [Need("anker", 20, 5000, 3000, 60), Need("eco", 20, 5000, 3000, 60, fixed_rate=True)]
    allocs, unmet = plan_charge(t0, t0 + timedelta(hours=6), needs, _slots(12, 0.1))
    eco = [a for a in allocs if a.device_id == "eco"]
    assert eco and {a.power_w for a in eco} == {3000}           # never a made-up 600 W it cannot do
    assert not unmet


def test_fixed_rate_battery_skipped_when_the_house_limit_has_no_room():
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    allocs, unmet = plan_charge(t0, t0 + timedelta(hours=2), [Need("eco", 20, 5000, 3000, 60, fixed_rate=True)], _slots(4, 0.1), ceiling_w=1500)
    assert allocs == [] and "eco" in unmet


def test_rate_learner_uses_the_median_and_ignores_tapering():
    from hp.core.sanity import RateLearner
    r = RateLearner()
    for w in (2900, 3000, 3100, 2950, 3050):
        assert not r.observe("e", True, w, 50)            # not enough samples yet
    assert r.observe("e", True, 3000, 50) and r.rates["e"] == 3000
    assert not r.observe("e", True, 200, 50)              # a battery tapering off is not its rate
    assert not r.observe("e", False, 3000, 50)            # not asked to charge
    assert not r.observe("e", True, 3000, 99)             # nearly full: it tapers
    assert RateLearner({"e": 2800}).rates == {"e": 2800}  # kept across restarts
    for soc in range(80, 97):                             # it slows towards the top: still 3 kW the next night (#885)
        assert not r.observe("e", True, 1200, soc)
    assert r.rates["e"] == 3000
    assert [r.observe("n", True, 1200, 90) for _ in range(6)][-1] and r.rates["n"] == 1200        # nothing known yet: better than a guess
    assert [r.observe("n", True, 2800, 40) for _ in range(12)].count(True) == 1 and r.rates["n"] == 2800


def test_slow_battery_gets_one_cycle_of_grace():
    from hp.core.sanity import next_unconfirmed
    assert next_unconfirmed(0, 0, True, True) == (0, 1)           # cloud lag: wait
    assert next_unconfirmed(0, 1, True, True) == (1, 1)           # still wrong a cycle later: count it
    assert next_unconfirmed(0, 0, True, False) == (1, 0)          # a local battery is counted at once
    assert next_unconfirmed(2, 1, False, True) == (0, 0)


def test_command_budget_caps_commands_but_never_the_hand_back():
    from hp.core.sanity import CommandBudget
    b = CommandBudget(limit=3)
    assert [b.allow("e", "d1", False) for _ in range(4)] == [True, True, True, False]
    assert b.allow("e", "d1", True)                               # Auto always goes through
    assert b.spent("e", "d1") and not b.spent("e", "d2") and not b.spent("f", "d1")
    kept = CommandBudget(3, b.dump("d1"))                         # after a restart (#1393)
    assert kept.spent("e", "d1") and not kept.allow("e", "d1", False) and kept.allow("e", "d1", True) and kept.used("e", "d2") == 0
    assert b.allow("e", "d2", False)                              # a new day starts again
    assert CommandBudget(3, {"a": ["d1", 2], "b": None, "c": ["d1"], "d": ["d1", "2"], "e": [1, 2], "f": ["d1", True], "g": ["d0", 3]}).dump("d1") == {"a": ["d1", 2]}      # (nor one of another day, #1422)


def test_explain_idle_names_the_main_blocker():
    from hp.core.sanity import explain_idle
    ok = dict(control_enabled=True, paused=False, dry_run=False, online=True, off_grid=False, protected=False,
              last_error=None, guard_held=False, unconfirmed=0)
    assert explain_idle(**ok) is None
    assert "Monitor only" in explain_idle(**{**ok, "control_enabled": False})
    assert "Offline" in explain_idle(**{**ok, "online": False, "control_enabled": False})
    assert explain_idle(**{**ok, "last_error": "rate limit"}) == "rate limit"
    assert "not confirmed" in explain_idle(**{**ok, "unconfirmed": 1})


def test_command_trace_records_whether_a_charge_command_did_anything():
    from hp.core.traces import CommandTrace
    t = CommandTrace()
    t.start("e", "charge", 0, "t0", 40, 0)
    assert t.observe("e", 30, 40, 100, "charge") is None                    # not yet
    rec = t.observe("e", 60, 40, 2400, "charge")
    assert rec["ok"] and rec["reaction_s"] == 60 and rec["peak_w"] == 2400
    t.start("e", "charge", 100, "t1", 40, 0)
    rec = t.observe("e", 800, 40, 0, "hold")                                # ten minutes of nothing
    assert not rec["ok"] and rec["reaction_s"] is None
    assert t.verdict("e") == "works"                                        # it did react once lately
    t.start("e", "hold", 900, "t2", 40, 0)
    assert t.observe("e", 910, 40, 0, "hold")["ok"]                         # a Hold is judged by the mode it reports


def test_a_small_battery_is_judged_against_its_own_charge_rate():
    # #1016
    from hp.core.traces import CommandTrace
    for most, power, works in ((400, 390, True), (400, 200, True), (400, 190, False), (3000, 390, False), (3000, 500, True), (0, 390, False),
                               (60, 45, False), (60, 55, True)):
        t = CommandTrace()
        for _ in range(3):
            t.start("e", "charge", 0, "t", 40, 0, most)
            t.observe("e", 700, 40.4, power, "charge")
            t.cancel("e")
        assert t.verdict("e") == ("works" if works else "unknown" if power >= 100 else "unreliable"), (most, power)      # (charging slowly proves nothing, #1337)


def test_charge_is_called_unreliable_only_after_repeated_failures_and_can_be_reset():
    from hp.core.traces import CommandTrace
    t = CommandTrace()
    for i in range(2):
        t.start("e", "charge", 0, "t", 40, 0)
        t.observe("e", 700, 40, 0, None)
        t.cancel("e")                                                       # handed back: the next one is another instruction
    assert t.verdict("e") == "unknown"
    t.start("e", "charge", 0, "t", 40, 0)
    t.observe("e", 700, 40, 0, None)
    assert t.verdict("e") == "unreliable"
    t.reset("e")
    assert t.verdict("e") == "unknown"
    assert CommandTrace(t.dump()).results == t.results                      # survives a restart
    assert CommandTrace({"e": [{"bad": 1}, "junk"]}).results["e"] == []     # damaged rows are dropped


def test_a_week_later_charge_is_tried_once_more():
    """#1337: three nights with the cloud not passing commands on, and the battery never charged again."""
    from datetime import datetime, timedelta, timezone

    from hp.core.traces import CommandTrace
    now = datetime.now(timezone.utc)

    def tried(t, days_ago, power):
        t.start("e", "charge", 0, (now - timedelta(days=days_ago)).isoformat(), 40, 0)
        rec = t.observe("e", 700, 40, power, None)
        t.cancel("e")
        return rec
    t = CommandTrace()
    for d in (9, 8, 6.9):
        tried(t, d, 0)
    assert t.verdict("e") == "unreliable"
    t.results["e"][-1]["at"] = (now - timedelta(days=7.1)).isoformat()
    assert t.verdict("e") == "unknown"                                      # a week on: one more try
    tried(t, 0, 0)
    assert t.verdict("e") == "unreliable"                                   # one is enough, not three again
    t.results["e"][-1]["at"] = (now - timedelta(days=7.1)).isoformat()
    tried(t, 0, 2000)
    assert t.verdict("e") == "works"
    assert tried(CommandTrace(), 0, 200)["inconclusive"] == "it charged slowly"


def test_a_command_sent_again_is_the_same_try():
    """#884: every retry (2 minutes apart) began the 10 minutes afresh."""
    from hp.core.traces import CommandTrace
    t = CommandTrace()
    recs = []
    for s in range(0, 3000, 10):                                            # it never answers, for 50 minutes
        if s % 120 == 0:
            t.start("e", "charge", s, f"t{s}", 40, 0)
        recs.append(t.observe("e", s, 40, 0, "auto"))
    assert [(r["ok"], r["at"]) for r in recs if r] == [(False, "t0")] and t.verdict("e") == "unknown"        # one try, not five
    t.start("e", "hold", 3000, "h", 40, 0)                                  # another instruction, then Charge again
    t.start("e", "charge", 3010, "c", 40, 0)
    assert t.observe("e", 3700, 40, 0, "auto")["at"] == "c"
    for n in range(3):                                                      # one that takes five minutes: noted as five minutes
        t.cancel("s")
        for s in range(0, 400, 10):
            if s % 120 == 0 and s < 300:
                t.start("s", "charge", s, "t", 40, 0)
            t.observe("s", s, 40, 2000 if s >= 300 else 0, None)
    assert [r["reaction_s"] for r in t.results["s"]] == [300, 300, 300] and t.grace("s", 120) == 3
    t.start("o", "charge", 0, "old", 40, 0)                                 # out of reach since: a new watch
    t.start("o", "charge", 5000, "new", 40, 0)
    assert t.observe("o", 5010, 42, 900, None)["at"] == "new"


def test_explain_idle_mentions_a_waiting_first_command():
    from hp.core.sanity import explain_idle
    ok = dict(control_enabled=True, paused=False, dry_run=False, online=True, off_grid=False, protected=False,
              last_error=None, guard_held=False, unconfirmed=0)
    assert "first command" in explain_idle(**ok, awaiting_confirm=True)
