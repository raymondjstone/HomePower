"""The look-ahead against the schedules themselves, asked minute by minute (#764): windows that do not start on a quarter
hour, across midnight, seasons, date overrides and both clock changes."""
import random
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from core.models import Desired, Mode
from core.preview import find_conflicts, preview
from core.schedule import ScheduleEntry, resolve_entry


def entry(i, start, end, mode=Mode.CHARGE, **kw):
    return ScheduleEntry(id=i, device_ids=frozenset(), start=start, end=end, desired=Desired(mode, 1000), **kw)


def test_a_window_off_the_quarter_hour_is_shown_as_it_is():
    now = datetime(2026, 12, 23, 1, 7)
    got = preview([entry("s", time(5, 20), time(5, 28))], ["a"], now)["a"]
    assert [(s.start, s.end) for s in got] == [(datetime(2026, 12, 23, 5, 20), datetime(2026, 12, 23, 5, 28))]
    clash = find_conflicts([entry("s", time(5, 20), time(5, 28)), entry("t", time(5, 25), time(6), Mode.HOLD)], ["a"], now, hours=24)
    assert [(c["start"].time(), c["end"].time()) for c in clash] == [(time(5, 25), time(5, 28))]


def test_a_window_in_the_hour_the_clocks_repeat_is_shown_to_the_minute_both_times():
    tz, utc = ZoneInfo("Europe/London"), timezone.utc
    now = datetime(2026, 10, 24, 20, 24, tzinfo=tz)
    got = preview([entry("s", time(1, 38), time(16, 34))], ["a"], now)["a"]
    assert [(s.start.astimezone(utc), s.end.astimezone(utc)) for s in got] == [
        (datetime(2026, 10, 25, 0, 38, tzinfo=utc), datetime(2026, 10, 25, 1, tzinfo=utc)), (datetime(2026, 10, 25, 1, 38, tzinfo=utc), datetime(2026, 10, 25, 16, 34, tzinfo=utc))]


@pytest.mark.parametrize("zone,day", [("Europe/London", date(2026, 3, 28)), ("Europe/London", date(2026, 10, 24)),
                                      ("Australia/Lord_Howe", date(2026, 4, 4)), ("America/New_York", date(2026, 12, 31))])
def test_the_look_ahead_is_what_the_schedules_say_each_minute(zone, day):
    rnd, tz = random.Random(day.toordinal()), ZoneInfo(zone)
    for _ in range(6):
        entries = []
        for i in range(rnd.randrange(1, 5)):
            kw = rnd.choice([{}, {"days": frozenset(rnd.sample(range(7), 4))}, {"on_date": day + timedelta(days=rnd.randrange(2))},
                             {"season_start": (12, 1), "season_end": (3, 28)}, {"all_day": True}, {"enabled": False}])
            entries.append(entry(f"s{i}", time(rnd.randrange(24), rnd.randrange(60)), time(rnd.randrange(24), rnd.randrange(60)),
                                 rnd.choice([Mode.CHARGE, Mode.HOLD]), priority=rnd.randrange(3), **kw))
        now = datetime.combine(day, time(rnd.randrange(24), rnd.randrange(60)), tz)
        segs = preview(entries, ["a"], now, hours=36)["a"]
        spans = [(s.start.astimezone(timezone.utc), s.end.astimezone(timezone.utc), s.source) for s in segs]
        t0 = now.astimezone(timezone.utc)
        for m in range(36 * 60):
            t = t0 + timedelta(minutes=m)
            said = [x[2] for x in spans if x[0] <= t < x[1]]
            e = resolve_entry(entries, "a", t.astimezone(tz))
            assert said == ([f"schedule {e.id}"] if e else []), (zone, now, t, said, e)


def test_the_look_ahead_shows_only_what_each_battery_will_be_told():
    """#945: a schedule asking for what a battery cannot do on command leaves that battery alone, in the plan as in the engine."""
    from core.engine import DevIn, World, compute
    from core.models import Actual, Capabilities, DeviceConfig
    from core.preview import carries_out
    rnd, now, told = random.Random(945), datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc), set()
    for _ in range(3000):
        modes = frozenset({Mode.AUTO, *rnd.sample([Mode.CHARGE, Mode.HOLD, Mode.DISCHARGE], rnd.randrange(4))})
        caps, solar = Capabilities(5000, 2000, 2000, 10, modes, power_control=rnd.random() < 0.5), rnd.choice([None, True, False])
        e = ScheduleEntry(id="s", device_ids=frozenset(), start=time(11), end=time(13), desired=Desired(rnd.choice([Mode.CHARGE, Mode.HOLD, Mode.DISCHARGE]), 1000),
                          source=rnd.choice(["grid", "solar", "both"]))
        cfg = DeviceConfig("a", "a", "x", caps)
        res = compute(World(now=now, devices=[DevIn(cfg, Actual(online=True, soc=50, power_w=0.0, mode=Mode.AUTO), has_solar=solar)], schedules=[e], grid_w=-1500 if caps.power_control and Mode.CHARGE in modes else 300))      # (spare solar: one that takes no power may be left to it, #1414)
        does = lambda _did, x, c=caps, s=solar: carries_out(c, s, x)
        shown = bool(preview([e], ["a"], now, hours=1, does=does)["a"])
        assert shown == res.reasons.get("a", "").startswith("schedule 's'"), (e.desired.mode, e.source, sorted(modes), caps.power_control, solar, res)
        told.add(shown)
    assert told == {True, False} and preview([e], ["a"], now, hours=1)["a"]


def test_a_clash_is_two_schedules_asking_for_different_things():
    """#948: where the charge comes from, the level to stop at and a shared power count too; what nobody is told does not."""
    now = datetime(2026, 12, 23, 1)

    def clash(a, b, does=None):
        def made(i, mode=Mode.CHARGE, power=1000, target=None, reserve=None, **kw):
            return ScheduleEntry(id=i, device_ids=frozenset(), start=time(2), end=time(3), desired=Desired(mode, power, target, reserve), **kw)
        return bool(find_conflicts([made("s", **a), made("t", **b)], ["a"], now, hours=12, does=does))

    assert not clash({}, {})
    assert clash({}, {"source": "solar"})
    assert clash({"target": 60}, {"target": 90})
    assert clash({"total_power_w": 3000}, {"total_power_w": 2000})
    assert not clash({"total_power_w": 3000, "power": 500}, {"total_power_w": 3000})          # (shared: its own power is not used)
    assert clash({"mode": Mode.DISCHARGE, "reserve": 10}, {"mode": Mode.DISCHARGE, "reserve": 40})
    assert not clash({"mode": Mode.HOLD, "power": 500}, {"mode": Mode.HOLD, "target": 60})     # (Hold has neither)
    assert not clash({"presence": "home"}, {"presence": "away", "mode": Mode.HOLD})            # (never both at once)
    assert not find_conflicts([ScheduleEntry(id=i, device_ids=frozenset({i}), start=time(2), end=time(3), desired=Desired(m))
                               for i, m in (("a", Mode.CHARGE), ("b", Mode.HOLD))], ["a", "b"], now, hours=12)      # (each its own battery)
    never, only_hold = (lambda did, e: False), (lambda did, e: e.desired.mode is Mode.HOLD)
    assert not clash({}, {"mode": Mode.HOLD}, never)
    assert clash({}, {"mode": Mode.HOLD}, only_hold)                                          # (the first wins: it may do nothing)


@pytest.mark.parametrize("day", [date(2026, 12, 23), date(2026, 10, 24), date(2026, 3, 28)])
def test_a_manual_override_comes_before_the_schedules_until_it_ends(day):
    """#949: also while the clocks change under it; an override to the battery's own control is a gap, and others keep their plan."""
    tz = ZoneInfo("Europe/London")
    now = datetime.combine(day, time(22, 10), tz)
    until = (now.astimezone(timezone.utc) + timedelta(hours=5, minutes=7)).astimezone(tz)
    rows = [entry("s", time(22), time(9), Mode.HOLD)]
    got = preview(rows, ["a", "b", "c"], now, hours=8, overrides={"a": (Desired(Mode.CHARGE, 700), until), "b": (Desired(Mode.AUTO), until)})
    end = now.astimezone(timezone.utc) + timedelta(hours=8)

    def spans(did):
        return [(s.start.astimezone(timezone.utc), s.end.astimezone(timezone.utc), s.mode, s.power_w, s.source) for s in got[did]]
    u, n = until.astimezone(timezone.utc), now.astimezone(timezone.utc)
    after = (u, end, "hold", 1000, "schedule s")
    assert spans("a") == [(n, u, "charge", 700, "manual override"), after]
    assert spans("b") == [after]
    assert spans("c") == [(n, end, "hold", 1000, "schedule s")]


def test_a_grid_event_takes_the_place_of_the_schedules():
    """#950: a battery that can be told to discharge runs the house, another is on its own control; an override still comes first."""
    tz = ZoneInfo("Europe/London")
    now = datetime(2026, 12, 23, 16, tzinfo=tz)
    a, b = datetime(2026, 12, 23, 17, 10, tzinfo=timezone.utc), datetime(2026, 12, 23, 18, 5, tzinfo=timezone.utc)
    got = preview([entry("s", time(16), time(20), Mode.HOLD)], ["x", "y", "z"], now, hours=4, events=[(a, b)], event_w={"x": 2500, "z": 900},
                  overrides={"z": (Desired(Mode.CHARGE, 700), now + timedelta(hours=2))})

    def spans(did):
        return [(s.start.strftime("%H:%M"), s.end.strftime("%H:%M"), s.mode, s.power_w, s.source) for s in got[did]]
    before, after = ("16:00", "17:10", "hold", 1000, "schedule s"), ("18:05", "20:00", "hold", 1000, "schedule s")
    assert spans("x") == [before, ("17:10", "18:05", "discharge", 2500, "grid event"), after]
    assert spans("y") == [before, after]
    assert spans("z") == [("16:00", "18:00", "charge", 700, "manual override"), ("18:00", "18:05", "discharge", 900, "grid event"), after]


def test_the_look_ahead_is_what_the_engine_then_does():
    """#949-#951: random homes with overrides, grid events, paid import, schedules and batteries that cannot do everything:
    what the look-ahead says of a moment is what the engine tells each battery when it comes."""
    from core.engine import DevIn, Settings, World, compute
    from core.models import Actual, Capabilities, DeviceConfig
    from core.preview import carries_out
    rnd, seen = random.Random(951), set()
    now = datetime(2026, 12, 23, 14, tzinfo=timezone.utc)
    for _ in range(400):
        caps = {d: Capabilities(5000, 2000, rnd.choice([0, 2000]), 10, frozenset({Mode.AUTO, *rnd.sample([Mode.CHARGE, Mode.HOLD, Mode.DISCHARGE], rnd.randrange(1, 4))}),
                                power_control=rnd.random() < 0.8) for d in "ab"}

        def span():
            a = now + timedelta(minutes=5 * rnd.randrange(80))
            return a, a + timedelta(minutes=5 * rnd.randrange(1, 40))
        rows = [ScheduleEntry(f"s{i}", frozenset(rnd.sample("ab", rnd.randrange(3))), time(rnd.randrange(14, 24), rnd.randrange(60)), time(rnd.randrange(24), rnd.randrange(60)),
                              Desired(rnd.choice([Mode.CHARGE, Mode.HOLD, Mode.DISCHARGE]), 900), priority=i) for i in range(rnd.randrange(3))]
        events, paid = [span() for _ in range(rnd.randrange(2))], [span() for _ in range(rnd.randrange(2))]
        forced = {d: (Desired(rnd.choice([m for m in caps[d].supported_modes]), 800), span()[1]) for d in "ab" if rnd.random() < 0.3}
        segs = preview(rows, ["a", "b"], now, hours=10, does=lambda d, e: carries_out(caps[d], None, e), overrides=forced, events=events,
                       event_w={d: c.max_discharge_w for d, c in caps.items() if Mode.DISCHARGE in c.supported_modes and c.power_control and c.max_discharge_w},
                       paid=paid, paid_w={d: c.max_charge_w for d, c in caps.items() if Mode.CHARGE in c.supported_modes})
        for _ in range(12):
            t = now + timedelta(seconds=rnd.randrange(10 * 3600))
            got = compute(World(now=t, devices=[DevIn(DeviceConfig(d, d, "x", c), Actual(online=True, soc=60, power_w=0.0, mode=Mode.AUTO)) for d, c in caps.items()],
                                schedules=rows, settings=Settings(paid_import=True), overrides={d: w for d, (w, until) in forced.items() if t < until},
                                grid_event=any(a <= t < b for a, b in events), price_now=-0.05 if any(a <= t < b for a, b in paid) else 0.2))
            for d in "ab":
                said = next(((s.mode, s.source) for s in segs[d] if s.start <= t < s.end), None)
                want, why = got.wants.get(d), got.reasons.get(d, "").replace("schedule '", "schedule ").split("'")[0].split(":")[0].split(" (")[0]
                told = None if want is None or want.mode is Mode.AUTO or why == "held" else (want.mode.value, why)
                # ('held': a protection while another battery charges, not part of the plan)
                seen.add(said and said[1].split(" s")[0])
                assert said == told, (d, t, said, told, got.reasons.get(d), sorted(caps[d].supported_modes))
    assert seen >= {None, "manual override", "grid event", "schedule", "paid to import"}


def test_a_battery_being_emptied_is_shown_so_over_its_schedules():
    """#1252: the plan went on showing the charge its schedule asks for, which is not sent while it is emptied."""
    now = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)
    cheap = [(now + timedelta(hours=3, minutes=30), now + timedelta(hours=9, minutes=30))]
    rows = [entry("s", time(23, 0), time(5, 0))]
    got = preview(rows, ["a", "b"], now, hours=24, empty=("a", now + timedelta(hours=12)), cheap=cheap)
    assert [(s.mode, s.source, (s.start - now) / timedelta(hours=1), (s.end - now) / timedelta(hours=1)) for s in got["a"]] == [
        ("discharge", "emptying", 0, 3.5), ("hold", "emptying", 3.5, 9.5), ("discharge", "emptying", 9.5, 12)]
    assert {s.source for s in got["b"]} == {"schedule s"}
    # while importing is paid for, it is not emptied
    paid = [(now + timedelta(hours=1), now + timedelta(hours=2))]
    got = preview(rows, ["a"], now, hours=24, empty=("a", now + timedelta(hours=12)), cheap=cheap, paid=paid)["a"]
    assert [((s.start - now) / timedelta(hours=1), (s.end - now) / timedelta(hours=1)) for s in got if s.source == "emptying"][:2] == [(0, 1), (2, 3.5)], got
