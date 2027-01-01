"""Battery health (#123): usable capacity measured from long runs, state of health from the batteries."""
from core.capacity import GAP_S, KEEP, PAUSE_S, CapacityLog

DAY = "2026-03-01"
CAP = 10000


def run(log, did, start_soc, end_soc, watts, t0=0.0, step=10.0, cap=CAP):
    """Feed a steady run from start_soc to end_soc at `watts` (an 8 kWh battery's worth of energy for the swing)."""
    swing = abs(end_soc - start_soc)
    energy_wh = 8000 * swing / 100                     # the battery really holds 8 kWh
    secs = energy_wh / abs(watts) * 3600
    n = int(secs / step)
    t, out = t0, None
    for i in range(n + 1):
        soc = start_soc + (end_soc - start_soc) * i / n
        out = log.observe(did, DAY, t, soc, watts, cap) or out
        t += step
    return t, out


def test_a_long_charge_then_a_long_discharge_measure_the_capacity():
    log = CapacityLog()
    t, _ = run(log, "a", 20, 80, 2000)
    # turning round ends the charging run: about 8 kWh
    est = log.observe("a", DAY, t, 80, -2000, CAP)
    assert est is not None and abs(est - 8000) < 100
    t, _ = run(log, "a", 80, 30, -2000, t0=t)
    est = log.observe("a", DAY, t + 10, 30, 0, CAP)          # idle: the run stays open through a short pause
    assert est is None
    k = t + 10
    while est is None and k < t + 2 * PAUSE_S:              # idle readings every minute: paused too long, the run ends
        k += 60
        est = log.observe("a", DAY, k, 30, 0, CAP)
    assert est is not None and abs(est - 8000) < 100 and k - t > PAUSE_S
    assert log.measured("a") is None                        # two estimates: not enough yet
    t, _ = run(log, "a", 30, 90, 1500, t0=t + 2000)
    log.observe("a", DAY, t, None, None, CAP)                # a missing reading ends the run
    assert abs(log.measured("a") - 8000) < 100
    assert log.warning("a", CAP) is None                     # exactly 80 %: not below it
    w = log.warning("a", 11000)
    assert w is not None and "about 8.0 kWh, 73% of the 11.0 kWh set" in w
    assert log.warning("a", 9000) is None                    # 8 of 9 kWh: fine


def test_losses_in_and_out_cancel_whichever_kind_of_run_came_last():
    """A 10 kWh battery losing 13% each way (as real ones do): charges read 11.5 kWh, discharges 8.7 kWh. The capacity is
    about 10 whatever the mix, and a week of one kind never pushes the other out."""
    day = lambda i: f"2026-03-{i:02d}"
    rows = [[day(1), 8700, -1]] + [[day(i), 11500, 1] for i in range(2, 28)]
    log = CapacityLog({"a": rows})
    assert abs(log.measured("a") - 10000) < 50 and len(log.est["a"]) == KEEP + 1 and log.est["a"][0][2] == -1
    log = CapacityLog({"a": [[day(1), 11500, 1]] + [[day(i), 8700, -1] for i in range(2, 9)]})
    assert abs(log.measured("a") - 10000) < 50 and CapacityLog(log.dump()).est == log.est
    # discharging runs only read low on a good battery: no warning until it is lower than that explains
    assert CapacityLog({"a": [[day(i), 7800, -1] for i in range(1, 9)]}).warning("a", CAP) is None
    assert "60% of the" in CapacityLog({"a": [[day(i), 6000, -1] for i in range(1, 9)]}).warning("a", CAP)
    assert "78% of the" in CapacityLog({"a": [[day(i), 7800, 1] for i in range(1, 9)]}).warning("a", CAP)
    # the runs HomePower measures say which kind they were
    log = CapacityLog()
    t, _ = run(log, "a", 20, 80, 2000)
    log.observe("a", DAY, t, 80, -2000, CAP)
    t, _ = run(log, "a", 80, 30, -2000, t0=t)
    log.observe("a", DAY, t, None, None, CAP)
    assert [r[2] for r in log.est["a"]] == [1, -1]


def test_one_kind_of_run_only_has_its_losses_taken_from_the_round_trip():
    """#795: charged in one go each night and used in short stretches, a 10 kWh battery read 11.4 kWh for good."""
    def log(wh, kind, round_trip, n=8):
        x = CapacityLog({"a": [[f"2026-03-{i:02d}", wh, kind] for i in range(1, n + 1)]})
        x.round_trip = lambda did: round_trip
        return x
    assert abs(log(11400, 1, 77.0).measured("a") - 10000) < 50 and abs(log(8770, -1, 77.0).measured("a") - 10000) < 50
    assert log(11400, 1, None).measured("a") == 11400 and log(11400, 0, 77.0).measured("a") == 11400    # not known: as it is
    assert log(11400, 1, 77.0, n=2).measured("a") is None
    # a round trip of 33 % is a socket's idle use, not what a long charge loses: at most 15 % is taken off
    assert log(10900, 1, 33.0).measured("a") == 9265 and log(10900, 1, 33.0).warning("a", CAP) is None
    # a battery that has lost capacity is warned about by what it holds, whichever kind of run there is
    assert "75% of the" in log(8500, 1, 77.0).warning("a", CAP) and "74% of the" in log(6500, -1, 77.0).warning("a", CAP)
    # with both kinds the losses cancel by themselves
    both = CapacityLog({"a": [["2026-03-01", 8700, -1], ["2026-03-02", 11500, 1], ["2026-03-03", 11500, 1]]})
    both.round_trip = lambda did: 50.0
    assert abs(both.measured("a") - 10000) < 50


def test_short_runs_gaps_and_impossible_figures_give_no_estimate():
    log = CapacityLog()
    t, _ = run(log, "a", 40, 60, 2000)                       # 20 points: too short
    assert log.observe("a", DAY, t, 60, -2000, CAP) is None
    log.observe("a", DAY, t + GAP_S + 1, 60, -2000, CAP)     # a gap ends the discharge run before it has moved
    t, _ = run(log, "a", 20, 80, 2000, t0=t + 500)
    est = log.observe("a", DAY, t + GAP_S + 1, 80, 0, CAP)    # a gap after a long run: the run still counts
    assert est is not None and abs(est - 8000) < 100
    log.est.clear()
    t, _ = run(log, "a", 20, 80, 2000, t0=t + 1000, cap=2000)   # 8 kWh measured on a battery set to 2 kWh: not believed
    assert log.observe("a", DAY, t, 80, -2000, 2000) is None
    assert log.est == {}
    assert log.observe("b", DAY, 0, None, None, CAP) is None   # no run, no reading: nothing
    # the charge level falls while the power reads 0 W (an X1's register can): the run's energy is not known, so it is dropped
    t, _ = run(log, "c", 90, 60, -2000)
    assert log.observe("c", DAY, t, 55, 0, CAP) is None and "c" not in log._run
    t, _ = run(log, "c", 55, 20, -2000, t0=t + 10)
    assert log.est.get("c") is None                          # (the new run started afresh: 35 points, not 70)
    # the charge level jumps 14 points in one step while discharging (an X1 recalibrating): the run is dropped, never a
    # capacity far too small (the 14 points moved with no energy)
    t, _ = run(log, "d", 90, 70, -900)
    assert log.observe("d", DAY, t, 56, -900, 25000) is None and "d" not in log._run
    t, _ = run(log, "d", 56, 40, -900, t0=t + 10)
    assert log.est.get("d") is None
    # a step of a few points (whole-point steps, a level updated late) is not a jump
    t, _ = run(log, "e", 90, 70, -2000)
    assert log.observe("e", DAY, t, 67, -2000, CAP) is None and "e" in log._run


def test_low_state_of_health_is_warned_about_and_the_log_is_saved_and_loaded():
    log = CapacityLog()
    assert log.warning("a", CAP, 65.0) == "it reports a state of health of 65%: it holds clearly less than when it was new"
    assert log.warning("a", CAP, 95.0) is None and log.warning("a", 0, None) is None
    rows = [[f"2026-03-{d:02d}", 9000] for d in range(1, 20)]
    back = CapacityLog({"a": rows + [["junk", 9000], ["2026-03-20", "x"], ["2026-03-21", -5], "bad"], "b": "x", "c": [["junk", 1]]})
    assert len(back.est["a"]) == KEEP and set(back.est) == {"a"}
    assert back.measured("a") == 9000.0
    assert CapacityLog(back.dump()).est == back.est
    back.forget("a")
    assert back.measured("a") is None
    assert CapacityLog(None).est == {} and CapacityLog("x").est == {}   # type: ignore[arg-type]


def test_x1_reads_its_state_of_health_and_ecoflow_sends_it():
    from hp.drivers.ecoflow import EcoFlowStreamDriver

    assert EcoFlowStreamDriver._soh({"soh": 97}) == 97.0
    assert EcoFlowStreamDriver._soh({"soh": 0, "cmsBattSoh": 98.5}) == 98.5
    assert EcoFlowStreamDriver._soh({"soh": True, "cmsBattSoh": 140}) is None
    assert EcoFlowStreamDriver._decode({"soc": 50, "soh": 99}).soh == 99.0


def test_heating_power_from_the_energy_balance():
    from core.models import Actual, heating_w

    a = lambda **k: Actual(online=True, **k)
    assert heating_w(a(ac_w=-500.0, power_w=400.0)) == 100.0                       # 500 W in, 400 W into the battery
    assert heating_w(a(ac_w=-200.0, power_w=400.0, pv_w=300.0)) == 100.0          # its own solar feeds the battery too
    assert heating_w(a(ac_w=-500.0, power_w=300.0, eps_w=150.0)) == 200.0         # its backup port is fed past it (#335)
    assert heating_w(a(ac_w=-950.0, power_w=950.0, eps_w=270.0)) == 0.0           # (live: an E5000 Pro grid-charging, port in use)
    assert heating_w(a(ac_w=-1050.0, power_w=950.0, eps_w=270.0)) == 100.0        # heating less than the port's load is seen
    assert heating_w(a(ac_w=-100.0, power_w=400.0, pv_w=300.0)) == 0.0           # all of it into the battery: none
    assert heating_w(a(ac_w=300.0, power_w=-300.0)) == 0.0                        # giving power out: not counted
    assert heating_w(a(ac_w=None, power_w=1.0)) is None and heating_w(a(ac_w=-5.0, power_w=None)) is None


def test_a_pack_added_starts_the_measuring_again():
    # #1013
    rows = [["2026-12-0%d" % n, 5000, kind] for n in range(1, 4) for kind in (1, -1)]
    for size, kept in ((10000, False), (3000, False), (5200, True), (4500, True), (6100, True), (6400, False)):
        log = CapacityLog({"a": rows, "b": rows})
        log.resized("a", size)
        assert ("a" in log.est, "b" in log.est) == (kept, True), size
        assert log.warning("a", size) is None
    few = CapacityLog({"a": rows[:2]})
    few.resized("a", 5000)
    assert "a" not in few.est                    # too few to tell which size they are of


def test_an_estimate_from_before_the_kind_was_recorded_does_not_keep_the_losses_in():
    """One old estimate among the newest six switched the correction for the losses off: 30.2 kWh for a battery of 25 (#1296)."""
    charges = [["2026-12-25", 30232, 1], ["2026-12-26", 29318, 1], ["2026-12-27", 29619, 1], ["2026-12-28", 30377, 1], ["2026-12-31", 30399, 1]]
    log = CapacityLog({"x": [["2026-12-23", 30202]] + charges, "few": [["2026-12-23", 30202]] + charges[:2], "out": [["2026-12-23", 8000]] + [[f"2026-12-2{n}", 6000, -1] for n in (5, 6, 7)]})
    log.round_trip = lambda did: 64.7 if did != "out" else None
    assert 25_000 < log.measured("x") < 26_000
    assert log.measured("few") == 30202                            # too few whose kind is known: all of them, as they are
    assert log.measured("out") == 6000 and log.warning("out", 9000) is None      # discharging only reads low on a good battery: no warning
