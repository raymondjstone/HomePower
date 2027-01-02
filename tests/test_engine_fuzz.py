"""Randomised worlds: whatever the inputs, the engine must never break a safety invariant."""
import random
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

import pytest

from core.dayplan import DayPlan
from core.engine import A_LITTLE, NO_ROOM, OWN_HOLDS, DevIn, Settings, World, compute
from core.goals import Goal
from core.grid_lag import meter_net_w
from core.limits import LEAST_W, needs_a_little
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.rates import RateTable
from core.schedule import ScheduleEntry

UTC = timezone.utc


def rand_world(rng: random.Random) -> World:
    now = datetime(2026, 11, 10, 0, 0, tzinfo=UTC) + timedelta(minutes=rng.randrange(0, 7 * 24 * 60, 5))
    devs = []
    for i in range(rng.randint(1, 4)):
        modes = frozenset(Mode) if rng.random() < 0.7 else frozenset({Mode.AUTO, Mode.HOLD})
        caps = Capabilities(rng.choice([2000, 5000, 10000]), rng.choice([0, 1000, 3000, 5000]),
                            rng.choice([0, 1000, 3000, 5000]), rng.choice([0, 10, 20]), modes)
        online = rng.random() > 0.15
        soc = rng.choice([None, 0, 5, 10, 12, 30, 50, 79, 80, 95, 100]) if online else None
        act = Actual(online=online, soc=soc, power_w=rng.uniform(-3000, 3000), mode=rng.choice(list(Mode)),
                     set_power_w=rng.choice([None, 0, 500, 2000]), grid_w=None)
        devs.append(DevIn(DeviceConfig(f"d{i}", f"d{i}", "x", caps, priority=rng.randint(-2, 2), extra={"role": rng.choice(["normal", "normal", "reserve"])}), act,
                          release_pending=rng.random() < 0.2, guard_held=rng.random() < 0.3,
                          controllable=rng.random() > 0.2, has_solar=rng.choice([None, True, False])))
    ids = [d.config.device_id for d in devs]
    scheds = []
    for k in range(rng.randint(0, 3)):
        start = time(rng.randrange(24), rng.choice([0, 30]))
        end = time(rng.randrange(24), rng.choice([0, 30]))
        if start == end:
            continue
        mode = rng.choice(list(Mode))
        scheds.append(ScheduleEntry(f"s{k}", frozenset(rng.sample(ids, rng.randint(0, len(ids)))), start, end,
                                    Desired(mode, rng.choice([None, 500, 2000, 9000]), target_soc=rng.choice([None, 60, 100]),
                                            reserve_soc=rng.choice([None, 30])),
                                    priority=rng.randint(0, 2), total_power_w=rng.choice([None, None, 4000]),
                                    presence=rng.choice(["any", "any", "home", "away"]),
                                    source=rng.choice(["grid", "grid", "solar", "both"]) if mode is Mode.CHARGE else "grid"))
    goals = [Goal(f"g{k}", frozenset(), rng.choice([60, 90, 100]), time(rng.randrange(24)), use_forecast=rng.random() < 0.5,
                  source=rng.choice(["grid", "grid", "solar", "both"]))
             for k in range(rng.randint(0, 2))]
    st = Settings(charge_cap_w=rng.choice([None, 2000, 6000]), discharge_cap_w=rng.choice([None, 2500]),
                  import_limit_w=rng.choice([None, 7000, 3000]), export_limit_w=rng.choice([None, 2000]),
                  zero_import_device=rng.choice([None] + ids), peak_shaving=rng.random() < 0.5,
                  backup_pct=rng.choice([30, 50]), save_for_peak=rng.random() < 0.4,
                  export_discharge=rng.random() < 0.4, wear_cost=rng.choice([0.0, 0.05]))
    return World(
        now=now, devices=devs, settings=st, schedules=scheds, goals=goals,
        overrides={rng.choice(ids): Desired(rng.choice(list(Mode)), rng.choice([None, 800]))} if rng.random() < 0.15 else {},
        grid_w=rng.choice([None, -6000, -1500, 0, 800, 4000, 9000]), backup_active=rng.random() < 0.2, away=rng.random() < 0.3,
        cheap_now=rng.choice([None, True, False]),
        grid_fresh=rng.random() > 0.15, export_better=rng.random() < 0.15,
        load_blocks=set(rng.sample(["charge", "discharge"], rng.randint(0, 2))),
        rates=rng.choice([None, RateTable(peak=30.0, offpeak=7.5, offpeak_start=time(23, 30), offpeak_end=time(5, 30))]),
        forecast_kwh=rng.choice([None, 4.0, 20.0]),
        solar_ceiling={i: rng.randint(10, 99) for i in ids if rng.random() < 0.4},
        export_price_now=rng.choice([None, 0.04, 0.3]), buyback_price=rng.choice([None, -0.02, 0.07, 0.3]),
        export_keep_pct=rng.choice([0, 30, 60]), grid_event=rng.random() < 0.15,
        day_plan=rng.choice([None, None, DayPlan(export_now_w=rng.choice([0, 800, 9000]), hold_now=rng.random() < 0.5)]),
        reserve_floor_pct=rng.choice([0, 0, 40]),
    )


def sunny_world(rng):
    """The same with panels on the batteries, some of them filling the inverter, and what each was told before."""
    w, devs = rand_world(rng), []
    for d in w.devices:
        pv, told = rng.choice([None, 0.0, 0.0, 40.0, 120.0, 700.0, 2000.0, 4500.0]), rng.choice([None, None, Mode.HOLD, Mode.CHARGE, Mode.DISCHARGE]) if d.controllable else None
        caps, p = replace(d.config.caps, power_control=rng.random() < 0.8), d.actual.power_w
        if pv and rng.random() < 0.5:
            p = -max(0.0, min(-min(p, 0.0), caps.max_discharge_w - pv))
        devs.append(replace(d, config=replace(d.config, caps=caps), commanded=told, release_pending=told is not None or d.release_pending, kept_pct=rng.choice([0, 0, 0, 20]),
                            actual=replace(d.actual, pv_w=pv, power_w=rng.choice([p, p, p, None, 0.0]), mode=told or d.actual.mode)))
    return replace(w, devices=devs)


A, C, D, H = Mode.AUTO, Mode.CHARGE, Mode.DISCHARGE, Mode.HOLD
ABILITIES = [({A, C, D}, True)] * 4 + [({A, C, D, H}, True)] * 2 + [({A, C, H}, False)] * 2 + [({A, D, H}, True), ({A, C}, True), ({A, C}, False)]


def mixed_world(rng):
    """The same with what real makes can and cannot do (many have no Hold, or take no power), and with the cold."""
    w, devs = sunny_world(rng), []
    for d in w.devices:
        modes, power = rng.choice(ABILITIES)
        told = d.commanded if d.commanded in modes else None
        devs.append(replace(d, config=replace(d.config, caps=replace(d.config.caps, supported_modes=frozenset(modes), power_control=power)), commanded=told, release_pending=told is not None,
                            out=rng.random() < 0.07, actual=replace(d.actual, mode=told or A, set_power_w=rng.choice([d.actual.set_power_w, 100]) if told in (C, D) else None,
                                                                    temp_c=rng.choice([None, 20.0, 20.0, 3.0, -5.0]), avail_charge_w=rng.choice([None, None, None, 0.0, 60.0, 900.0]))))
    return replace(w, devices=devs)


def test_no_rule_is_forgotten_for_what_a_battery_cannot_do():
    """A battery without Hold was charged a little instead also below 0 °C (#1425) and where a load rule stops all charging (#1426)."""
    rng, little = random.Random(77), 0
    for n in range(12000):
        w = mixed_world(rng)
        r = compute(w)
        for d in w.devices:
            did, a, caps = d.config.device_id, d.actual, d.config.caps
            want, why = r.wants.get(did), r.reasons.get(did, "")
            if want is None:
                continue
            ctx = f"world #{n}: {did} {want} ({why})"
            assert want.mode in caps.supported_modes, ctx
            if want.mode is not C:
                continue
            assert not (a.online and a.temp_c is not None and a.temp_c < 0) or why.startswith("export limit"), ctx
            assert "charge" not in w.load_blocks or why.startswith(("manual override", "backup reserve")), ctx
            assert not (a.online and a.avail_charge_w == 60.0 and caps.power_control) or (want.power_w or 0) <= 60 or why.startswith("export limit"), ctx
            if A_LITTLE in why:
                little += 1
                assert needs_a_little(caps) and want.power_w is not None and want.power_w <= LEAST_W, ctx
    assert little > 100


def sun_all_used(w, d, r):
    """Do the house and the batteries told to charge use the sun as it comes (so that Hold keeps none from anybody, #1371, #1378)?"""
    if w.grid_w is None or not w.grid_fresh:
        return False
    on = [x.actual for x in w.devices if x.actual.online]
    stored = sum(min(max(0.0, a.pv_w or 0.0), max(0.0, a.power_w or 0.0)) for a in on)
    charged = sum(x.power_w if x.power_w is not None else 9000 for x in r.wants.values() if x.mode is Mode.CHARGE)
    return w.grid_w - sum(meter_net_w(a) for a in on) + charged - (0 if charged else stored) >= -100.5 and d.actual.pv_w < 0.9 * d.config.caps.max_discharge_w


@pytest.mark.parametrize("make", [rand_world, sunny_world])
def test_engine_invariants_hold_for_random_worlds(make):
    rng = random.Random(1234)
    for n in range(4000):
        w = make(rng)
        r = compute(w)
        by = {d.config.device_id: d for d in w.devices}
        ctx = f"world #{n}"
        tot_c = tot_d = 0
        for did, want in r.wants.items():
            d, caps = by[did], by[did].config.caps
            assert did in by, ctx
            assert want.mode in caps.supported_modes, f"{ctx}: {did} given unsupported {want.mode}"
            if want.mode is Mode.CHARGE:
                assert want.power_w is None or 0 <= want.power_w <= caps.max_charge_w, f"{ctx}: charge power {want.power_w} > {caps.max_charge_w}"
                tot_c += want.power_w or 0
            if want.mode is Mode.DISCHARGE:
                assert want.power_w is None or 0 <= want.power_w <= caps.max_discharge_w, f"{ctx}: discharge power"
                tot_d += (want.power_w or 0) if d.controllable else 0     # the cap is on what is sent: a monitor-only battery is shown, not sent
                reason = r.reasons[did]
                if d.actual.online and d.actual.soc is not None and not reason.startswith("manual override"):
                    floor = max(caps.min_soc, w.settings.backup_pct) if w.backup_active else caps.min_soc
                    assert d.actual.soc > floor, f"{ctx}: discharge at soc {d.actual.soc} <= floor {floor} ({reason})"
                if d.actual.online and d.controllable and d.actual.soc is None:
                    # its charge level unread: no floor can be kept, so only the user's own override discharges it (#300)
                    assert reason.startswith("manual override"), f"{ctx}: discharge with the charge level unknown ({reason})"
                if "discharge" in w.load_blocks:
                    assert reason.startswith(("manual override", "backup reserve")), f"{ctx}: discharge despite load rule ({reason})"
                if reason.startswith("paid export"):
                    assert w.settings.export_discharge and d.controllable and caps.power_control, f"{ctx}: paid export on an unusable battery"
                    assert d.actual.soc > max(caps.min_soc, w.export_keep_pct), f"{ctx}: paid export below the keep level"
                if reason.startswith("grid event"):
                    assert w.grid_event and d.controllable, f"{ctx}: grid event discharge without an event"
            if w.grid_event and want.mode is Mode.CHARGE:
                # the export limit charges from power that would otherwise go out over the limit, never from the grid
                assert r.reasons[did].startswith(("manual override", "backup reserve", "export limit")) or not d.controllable or not d.actual.online, \
                    f"{ctx}: charging during a grid event ({r.reasons[did]})"
            if want.mode is Mode.CHARGE and "charge" in w.load_blocks:
                assert r.reasons[did].startswith(("manual override", "backup reserve")), f"{ctx}: charge despite load rule"
            if want.mode is not Mode.AUTO and r.reasons[did] in ("peak shaving", "export limit"):
                assert d.controllable and d.actual.online, f"{ctx}: guard used an unusable battery"
            if r.reasons[did].startswith(("kept in reserve", "saving charge")):
                assert want.mode is Mode.HOLD and d.controllable and d.actual.online, f"{ctx}: hold-back on an unusable battery"
                assert (d.actual.pv_w or 0) <= 100 or sun_all_used(w, d, r), f"{ctx}: {did} held with sun to spare ({r.reasons[did]})"
            assert r.reasons.get(did), f"{ctx}: no reason for {did}"
            stopped = "a protected load is running" in r.reasons[did]             # held for a load rule: it says so (#1234)
            assert not stopped or want.mode is Mode.HOLD and w.load_blocks, f"{ctx}: {want.mode} said to be held for a load"
            if want.mode is Mode.HOLD and r.reasons[did] == "grid event" and not r.guard_held[did]:      # (at its own floor: told by guard_held)
                raise AssertionError(f"{ctx}: held in a grid event without saying why")
        kept = w.reserve_floor_pct if "discharge" not in w.load_blocks else 101
        for d in w.devices:         # nothing else decided: a battery that runs the house is not left to feed the car (#843) or go below a reserve (#844)
            a, caps = d.actual, d.config.caps
            if (d.config.device_id not in r.wants and d.controllable and a.online and not a.off_grid and Mode.HOLD in caps.supported_modes
                    and (a.power_w or 0) < -50 and a.soc is not None and kept > caps.min_soc):
                net = sum(meter_net_w(x.actual) for x in w.devices if x.actual.online)
                assert a.soc >= kept or w.grid_w is not None and w.grid_fresh and w.grid_w - net <= 50, f"{ctx}: {d.config.device_id} left to drain"
        if w.settings.discharge_cap_w is not None:
            assert tot_d <= w.settings.discharge_cap_w + 1, f"{ctx}: discharge total {tot_d} over cap"
        # every battery we forced earlier and nothing instructs gets handed back
        for d in w.devices:
            if d.release_pending and d.config.device_id not in r.wants:
                raise AssertionError(f"{ctx}: forced battery {d.config.device_id} neither instructed nor released")
        # guard_held is only reported for instructed batteries
        assert set(r.guard_held) <= set(r.wants) | set(by)


def test_one_that_is_to_stay_as_it_is_changes_little_else():
    """Held for a while (#1387, #1388): no order but a charge or none becomes a Hold, nothing becomes Auto that was not, nothing
    done by hand changes (but where that is what came and went), and neither limit is used more."""
    rng, held = random.Random(11), 0
    for n in range(4000):
        w = sunny_world(rng)
        was = compute(w)
        stay = [replace(d, flaps=True, held_why=why + NO_ROOM if rng.random() < 0.5 else rng.choice(OWN_HOLDS) if d.commanded is Mode.HOLD else "")
                if not d.config.caps.power_control and (why := was.reasons.get(d.config.device_id, "held: ")) is not None else d for d in w.devices]
        r = compute(replace(w, devices=stay))
        for d in stay:
            did = d.config.device_id
            a, b, why = was.wants.get(did), r.wants.get(did), r.reasons.get(did, "")
            if a == b or not d.flaps:
                continue
            assert was.reasons.get(did) != "manual override" or d.held_why == "manual override" + NO_ROOM, (n, did, a, b)
            if b is not None and b.mode is Mode.HOLD:
                assert d.commanded is Mode.HOLD and (a is None or a.mode is Mode.AUTO) and not (w.grid_event or w.backup_active) \
                    or a.mode is Mode.CHARGE or "no room for its full power" in was.reasons[did], (n, did, a, b, why)
                held += 1
            else:
                assert b is None or b.mode is not Mode.AUTO or a is None, (n, did, a, b, why)
        for mode, cap in ((Mode.CHARGE, w.settings.charge_cap_w), (Mode.DISCHARGE, w.settings.discharge_cap_w)):
            told = sum(x.power_w if x.power_w is not None else getattr(by.caps, f"max_{mode.value}_w") for did, x in r.wants.items()
                       if x.mode is mode and (by := next(d for d in stay if d.config.device_id == did).config) and next(d for d in stay if d.config.device_id == did).controllable)
            assert cap is None or told <= cap + 1, (n, mode, told, cap)
    assert held > 5, held


def test_a_battery_that_can_give_nothing_changes_nothing_for_the_others():
    """Protecting itself, or down at its own backup reserve: the others are told what they would be without it (#1050, #1051, #1152)."""
    rng, said = random.Random(5), 0
    for n in range(6000):
        w = rand_world(rng)
        i = rng.randrange(len(w.devices))
        d, protects = w.devices[i], rng.random() < 0.5
        did, caps = d.config.device_id, d.config.caps
        if len(w.devices) < 2 or w.settings.zero_import_device == did or did in w.overrides:
            continue
        act = replace(d.actual, online=True, power_w=0.0, set_power_w=None, mode=Mode.HOLD)
        if protects:
            idle = replace(d, controllable=True, release_pending=False, guard_held=False, out=True, actual=replace(act, soc=80, protected=True))
        else:
            caps = replace(caps, max_charge_w=0, max_discharge_w=3000, min_soc=10, supported_modes=frozenset({Mode.AUTO, Mode.HOLD, Mode.DISCHARGE}))
            idle = replace(d, controllable=True, release_pending=False, kept_pct=40, actual=replace(act, soc=40), config=replace(d.config, caps=caps))
        rest = [o for o in w.devices if o is not d]
        if not all(o.actual.online and o.actual.soc is not None for o in rest):
            continue                    # (with nobody else to give it, it is told all the same: #1050)
        got = compute(replace(w, devices=[idle if o is d else o for o in w.devices]))
        alone = compute(replace(w, devices=rest))
        for o in rest:
            k = o.config.device_id
            if o.controllable:          # (one that is only watched is shown what it would be told beside the other)
                assert got.wants.get(k) == alone.wants.get(k), f"world #{n}: {k}, {got.reasons.get(k)} / {alone.reasons.get(k)}"
                said += k in alone.wants
    assert said > 1000


def test_guards_only_worlds_and_charge_ceiling():
    from core.limits import charge_ceiling
    rng = random.Random(99)
    fired = {"peak shaving": 0, "export limit": 0}
    for n in range(12000):
        w = rand_world(rng)
        w.schedules, w.goals, w.overrides, w.backup_active = [], [], {}, False
        w.settings.zero_import_device = None
        r = compute(w)
        by = {d.config.device_id: d for d in w.devices}
        S = w.settings
        online_net = sum(d.actual.power_w or 0.0 for d in w.devices if d.actual.online)
        ceiling = charge_ceiling(S.charge_cap_w, S.import_limit_w, w.grid_w, online_net)
        tot_c = sum((x.power_w or 0) for x in r.wants.values() if x.mode is Mode.CHARGE)
        if ceiling is not None:
            assert tot_c <= ceiling + 1, f"world {n}: total charge {tot_c} over ceiling {ceiling}"
        for did, want in r.wants.items():
            why = r.reasons[did]
            if why == "peak shaving":
                fired[why] += 1
                assert S.peak_shaving and S.import_limit_w and w.grid_w is not None
                cur = sum(max(0.0, -(by[x].actual.power_w or 0.0)) for x in by)
                assert w.grid_w + cur > S.import_limit_w * 0.95 - 1, f"world {n}: shaving while under the limit"
                assert want.mode is Mode.DISCHARGE or (want.mode is Mode.HOLD and S.discharge_cap_w is not None), f"world {n}: {want}"
            if why == "export limit":
                fired[why] += 1
                # (what those told to discharge will give more than now, and what they or those held take in no longer, goes out as well)
                turns = sum(max(0.0, (0 if o.mode is Mode.HOLD else by[x].config.caps.max_discharge_w if o.power_w is None else o.power_w) + (by[x].actual.power_w or 0.0))
                            for x, o in r.wants.items() if o.mode in (Mode.DISCHARGE, Mode.HOLD) and by[x].actual.online)
                assert S.export_limit_w and w.grid_w is not None and turns - w.grid_w > S.export_limit_w * 0.95 - 1
                assert want.mode is Mode.CHARGE or (want.mode is Mode.HOLD and ceiling is not None), f"world {n}: {want}"   # HOLD = a cap cut it to zero
                assert by[did].actual.soc < 98
    assert fired["peak shaving"] > 100 and fired["export limit"] > 100, fired
