"""Power cuts told of and got ready for (#1439, #1440), what a long one may be worth (#1444), free electricity sessions (#1442), the
solar forecast's percentage learnt (#1445), and what each money setting would save (#1441)."""
import random
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from core import cutnews as cn, forecast_trust as ft, freepower as fp, powercuts as pc, savings as sv
from core.engine import Settings, compute
from core.idle import idle_settings
from core.insights import GridEvents
from core.models import Mode
from core.preview import preview
from core.routes import group_of
from core.settings import DEFAULTS, SettingsError, build, clean
from core.tariffs import parse_tariffs
from core.whatif import simulate
from test_engine import dev, world

UK = ZoneInfo("Europe/London")
NOW = datetime(2027, 1, 4, 12, 0, tzinfo=UK)


def cut(ref="A", planned=False, start=None, fix=None):
    return pc._cut(ref, planned, "EH14 2BN", start=start, fix=fix)


# ---------------------------------------------------------------- #1439

def test_a_cut_is_told_once_then_only_what_changes_then_its_end():
    told = {}
    tell = lambda *cuts, at=NOW: cn.follow(told, list(cuts), "SSEN", at, UK)      # noqa: E731
    n = tell(cut(fix="2027-01-04T15:00+00:00"))
    (key, text, raised), = n.say
    assert raised and key.startswith("event_powercut_") and "expected back at 15:00 on 04-01-2027" in text and "SSEN" in text and len(n.log) == 1
    assert group_of(key) == "weather"
    for _ in range(3):
        n = tell(cut(fix="2027-01-04T15:20+00:00"))                                # 20 minutes: not worth a message
        assert n.say == [] and list(told) == [key]
    n = tell(cut(fix="2027-01-04T15:40+00:00"))                                    # small changes add up
    assert n.say[0][0] == key and "power back by 15:40 on 04-01-2027, was 15:00 on 04-01-2027" in n.say[0][1] and n.say[0][2]
    n = tell(cut(fix=None))
    assert "a time not given" in n.say[0][1] and "No time is given yet" in n.say[0][1]
    n = tell()
    assert n.say == [(key, "the power cut for your postcode is no longer listed by SSEN: the power should be back.", False)] and told == {}


def test_planned_work_begins_moves_is_cancelled_or_has_its_time():
    told = {}
    tell = lambda *cuts, at=NOW: cn.follow(told, list(cuts), "NPG", at, UK)      # noqa: E731
    p = dict(planned=True, start="2027-01-06T09:00+00:00", fix="2027-01-06T15:00+00:00")
    n = tell(cut(**p))
    assert "Planned power cut for your postcode, from 09:00 on 06-01-2027, power back by 15:00 on 06-01-2027." in n.say[0][1]
    n = tell(cut(**{**p, "start": "2027-01-07T09:00+00:00", "fix": "2027-01-07T15:00+00:00"}))
    assert "starts 09:00 on 07-01-2027, was 09:00 on 06-01-2027" in n.say[0][1]
    n = tell(cut(**{**p, "start": None, "fix": "2027-01-07T15:00+00:00"}))
    assert "starts at a time not given" in n.say[0][1]
    n = tell(cut(**p))
    assert "was not given" in n.say[0][1]
    n = tell(cut())                                                                 # the same reference, now a fault
    assert "it is now listed as a power cut" in n.say[0][1]
    told.clear()
    tell(cut(**p))
    n = tell()
    assert "cancelled or moved" in n.say[0][1] and "of 09:00 on 06-01-2027" in n.say[0][1] and not n.say[0][2]
    tell(cut(**p))
    assert tell(at=NOW + timedelta(days=3)).say[0][1:] == ("", False) and told == {}            # it has had its time: taken down without a word
    tell(cut(**p))
    assert "should be back" in tell(at=datetime(2027, 1, 6, 11, tzinfo=UK)).say[0][1]            # gone while it was to be under way
    assert tell(cut(**p), at=NOW + timedelta(days=3)).say == []                                   # over, and still listed
    tell(cut("N", True))
    assert "no longer listed" in tell().say[0][1]                                                # planned, with no time at all


def test_cuts_without_a_reference_and_two_at_once():
    told = {}
    a, b = cut("", True, "2027-01-06T09:00+00:00"), cut("", True, "2027-01-09T09:00+00:00")
    assert len(cn.follow(told, [a, b, cut(""), cut("")], "SP", NOW, UK).say) == 4 and len(told) == 4
    n = cn.follow(told, [cut(""), b, a, cut("")], "SP", NOW, UK)
    assert n.say == [] and len(told) == 4
    assert cn._moved("2027-01-06", "2027-01-06T00:00+00:00", UK)                                 # a day, and now an hour
    day = cn.follow({}, [cut("D", True, "2027-01-06")], "ENW", NOW, UK).say[0][1]
    assert "from 06-01-2027." in day


def test_cuts_sharing_a_reference_in_another_order_are_not_news():
    """Work over more days, one reference (#1447): the same list in another order says nothing; one moved says that one."""
    days = [cut(planned=True, start=(NOW + timedelta(days=d)).isoformat(), fix=(NOW + timedelta(days=d, hours=6)).isoformat()) for d in (1, 2, 3)]
    told = {}
    assert len(cn.follow(told, days, "X", NOW, UK).say) == 3
    assert cn.follow(told, days[::-1], "X", NOW, UK).say == [] == cn.follow(told, [days[1], days[2], days[0]], "X", NOW, UK).say
    later = cut(planned=True, start=(NOW + timedelta(days=5)).isoformat(), fix=(NOW + timedelta(days=5, hours=6)).isoformat())
    (_, text, _), = cn.follow(told, [later, days[2], days[0]], "X", NOW, UK).say
    assert "starts 12:00 on 09-01-2027, was 12:00 on 06-01-2027" in text, text


def test_what_was_told_survives_a_restart_and_damage():
    told = {}
    cn.follow(told, [cut(fix="2027-01-04T15:00+00:00")], "SP", NOW, UK)
    assert cn.stored(told) == told
    good = next(iter(told.values()))
    for bad in (None, [], {"x": good}, {"event_powercut_1": 3}, {"event_powercut_1": {"ref": "A"}}, {"event_powercut_1": {**good, "fix": 5}},
                {"event_powercut_1": {**good, "planned": "yes"}}, {"event_powercut_1": {**good, "ref": None}}):
        assert cn.stored(bad) == {}


def test_planned_work_as_the_batteries_get_ready_for_it():
    def spans(**kw):
        return [(a.astimezone(UK), b.astimezone(UK)) for a, b, _ in cn.planned([cut(planned=True, **kw)], UK)]
    d = lambda day, h=0: datetime(2027, 1, day, h, tzinfo=UK)      # noqa: E731
    assert spans(start="2027-01-06T09:00+00:00", fix="2027-01-06T15:00+00:00") == [(d(6, 9), d(6, 15))]
    assert spans(start="2027-01-06") == [(d(6), d(7))]                                             # a day only: all of it
    assert spans(start="2027-01-06T09:00+00:00") == [(d(6, 9), d(6, 17))] == spans(start="2027-01-06T09:00+00:00", fix="2027-01-05T09:00+00:00")
    assert spans(start="2027-01-06T09:00+00:00", fix="2027-01-20T09:00+00:00") == [(d(6, 9), d(7, 9))]
    assert spans() == [] == spans(start="soon") and cn.planned([cut(start="2027-01-06T09:00+00:00")], UK) == []      # no time; a fault


# ---------------------------------------------------------------- #1444

def test_what_a_long_power_cut_may_be_worth():
    end = NOW - timedelta(hours=1)
    of = lambda *hours: [(end - timedelta(days=9 * i) - timedelta(hours=h), end - timedelta(days=9 * i)) for i, h in reversed(list(enumerate(hours)))]      # noqa: E731
    assert cn.claim([], NOW, "") is None and cn.claim(of(11.9), NOW, "") is None
    mark, text = cn.claim(of(12.5), NOW, "")
    assert "12 h 30 min, from 22:30 on 03-01-2027 to 11:00 on 04-01-2027" in text and "after 12 hours" in text and "ofgem.gov.uk" in text and "number" not in text
    assert cn.claim(of(12.5), NOW, mark) is None and cn.claim(of(12.5), NOW + timedelta(days=8), "") is None
    assert cn.claim(of(3, 3, 3, 3), NOW, "") is None
    _, text = cn.claim(of(3, 3, 3, 3, 3), NOW, "")
    assert "power cut number 5 of 3 hours or more since 1 April" in text and "normally owes" not in text
    assert cn.claim(of(2, 3, 3, 3, 3, 3), NOW, "") is None                                         # the last one is a short one
    april = datetime(2027, 4, 3, 12, tzinfo=UK)
    assert cn.claim([(april - timedelta(days=9 * i, hours=3), april - timedelta(days=9 * i)) for i in range(5, -1, -1)], april, "") is None      # a new year


def test_a_long_power_cut_when_the_clocks_change():
    def said(a, b):
        return cn.claim([(a, b)], b + timedelta(hours=1), "")
    assert said(datetime(2027, 3, 27, 20, 0, tzinfo=UK), datetime(2027, 3, 28, 8, 30, tzinfo=UK)) is None          # 11 h 30 min
    assert "12 h 30 min" in said(datetime(2027, 10, 30, 20, 0, tzinfo=UK), datetime(2027, 10, 31, 7, 30, tzinfo=UK))[1]
    b = {"a": fp.Battery(10000, 2000, 10)}
    plain = fp.ceilings(b, datetime(2027, 1, 5, 0, 30, tzinfo=UK), datetime(2027, 1, 5, 2, 30, tzinfo=UK), 0, None)
    assert fp.ceilings(b, datetime(2027, 3, 28, 0, 30, tzinfo=UK), datetime(2027, 3, 28, 3, 30, tzinfo=UK), 0, None) == plain


def test_outages_that_are_over_merged_between_batteries():
    g, t = GridEvents(), datetime(2027, 1, 3, tzinfo=timezone.utc)
    for did, a, b in (("x", 0, 5), ("y", 1, 6), ("x", 20, 22)):
        g.observe(did, did, True, t + timedelta(hours=a), 80)
        g.observe(did, did, False, t + timedelta(hours=b), 50)
    since = (t - timedelta(days=1)).isoformat()
    now = t + timedelta(hours=30)
    assert g.spans(since, now) == [(t, t + timedelta(hours=6)), (t + timedelta(hours=20), t + timedelta(hours=22))]
    assert g.outages_since(since, now) == (2, 480.0) and g.outages_since((t + timedelta(hours=10)).isoformat(), now) == (1, 120.0)
    g.observe("x", "x", True, t + timedelta(hours=25), 50)
    assert len(g.spans(since, now)) == 2 and g.outages_since(since, now)[0] == 3                     # one still going on is not over


# ---------------------------------------------------------------- #1442

def test_room_for_a_free_session():
    a, b = NOW + timedelta(hours=1), NOW + timedelta(hours=3)
    cell = fp.Battery(10000, 3000, 10, 100, 1.0)
    assert fp.ceilings({"a": cell}, a, b, 0, None) == {"a": 40}                                       # 6 of 10 kWh will go in
    assert fp.ceilings({"a": cell}, a, b, 2000, None) == {"a": 60}                                    # 2 kWh go out of it before
    assert fp.ceilings({"a": cell}, a, b, 2000, 1500) == {"a": 90}                                    # half of its power under the limit
    assert fp.ceilings({"a": cell}, a, b, 7000, None) == {} and fp.ceilings({"a": cell}, a, b, 0, 0) == {}
    assert fp.ceilings({"a": fp.Battery(5000, 5000, 20)}, a, b, 1000, None) == {"a": 40}              # never below its minimum and what the house needs
    assert fp.ceilings({"a": cell, "b": fp.Battery(0, 800, 0)}, a, b, 0, None) == {"a": 40}
    assert fp.ceilings({}, a, b, 0, None) == {} == fp.ceilings({"a": fp.Battery(0, 0, 0)}, a, b, 0, None)
    assert fp.coming([(a, b), (NOW - timedelta(hours=1), NOW), (NOW + timedelta(days=2), NOW + timedelta(days=3))], NOW) == (a, b)
    assert fp.coming([(NOW + timedelta(days=2), NOW + timedelta(days=3))], NOW) is None


def test_the_batteries_charge_during_a_free_session_and_stop_short_before_it():
    r = compute(world([dev(soc=50)], free_now=True))
    assert r.wants["a"].mode is Mode.CHARGE and r.wants["a"].target_soc == 100 and r.reasons["a"] == "free electricity session"
    full = compute(world([dev(soc=100)], free_now=True))
    assert full.wants["a"].mode is Mode.HOLD and full.reasons["a"].startswith("free electricity: full, and held")
    event = compute(world([dev(soc=50)], free_now=True, grid_event=True))
    assert event.wants["a"].mode is Mode.DISCHARGE
    from core.engine import _ceiling
    w = world([dev()], solar_ceiling={"a": 70, "b": 40}, free_ceiling={"a": 60, "b": 50, "c": 80})
    assert [_ceiling(w, d) for d in "abcd"] == [(60, "the free electricity session"), (40, "solar"), (80, "the free electricity session"), (None, "solar")]


def test_a_charge_before_a_free_session_stops_short():
    from datetime import time
    from core.goals import Goal
    from core.models import Desired
    from core.rates import RateTable
    from core.schedule import ScheduleEntry
    r = compute(world([dev(soc=50)], goals=[Goal("g", frozenset(), 100, time(7, 0))], rates=RateTable(peak=0.3, offpeak=0.07, offpeak_start=time(0, 30), offpeak_end=time(5, 30)), free_ceiling={"a": 60}))
    assert any("charges to 60% from the grid, leaving room for the free electricity session" in n for n in r.notes), r.notes
    always = ScheduleEntry("s", frozenset(), time(0), time(0), Desired(Mode.CHARGE, 1000, target_soc=100), all_day=True)
    r = compute(world([dev(soc=50)], schedules=[always], free_ceiling={"a": 60}))
    assert r.wants["a"].target_soc == 60 and "room left for the free electricity session" in r.reasons["a"]


def test_a_free_session_in_the_plan():
    a, b = NOW + timedelta(hours=1), NOW + timedelta(hours=2)
    got = preview([], ["a", "b"], NOW, 4, free=[(a, b)], paid=[(b, b + timedelta(hours=1))], paid_w={"a": 3000})
    assert [(x.mode, x.source, x.power_w) for x in got["a"]] == [("charge", "free electricity", 3000), ("charge", "paid to import", 3000)] and got["b"] == []
    assert got["a"][0].start == a and got["a"][0].end == b


# ---------------------------------------------------------------- #1445

def rows(n, share, today="2027-01-04", forecast=10.0):
    end = date.fromisoformat(today)
    return {(end - timedelta(days=i + 1)).isoformat(): (forecast, share(i) * forecast) for i in range(n)}


def test_how_much_of_the_forecast_the_panels_give():
    assert ft.learn({}, "2027-01-04") == {"pct": None, "days": 0, "need": 10} and ft.learn(rows(9, lambda i: 0.8), "2027-01-04")["pct"] is None
    assert ft.learn(rows(30, lambda i: 0.8), "2027-01-04") == {"pct": 80, "days": 30, "need": 10}
    assert ft.learn(rows(30, lambda i: 0.0 if i in (3, 9) else 5.0 if i == 4 else 0.8), "2027-01-04")["pct"] == 80     # days the meter was off
    assert ft.learn(rows(30, lambda i: 0.1), "2027-01-04")["pct"] == 50 and ft.learn(rows(30, lambda i: 3), "2027-01-04")["pct"] == 130
    assert ft.learn({**rows(30, lambda i: 0.8), "2027-01-04": (10, 90)}, "2027-01-04")["pct"] == 80                    # today is not over
    assert ft.learn(rows(60, lambda i: 0.8 if i < 42 else 0.5), "2027-01-04") == {"pct": 80, "days": 42, "need": 10}
    assert ft.learn(rows(30, lambda i: 0.8, forecast=0.2), "2027-01-04")["days"] == 0 and ft.learn({d: (None, 3) for d in rows(30, lambda i: 1)}, "2027-01-04")["days"] == 0


def test_learnt_beats_the_forecast_as_given_on_made_up_panels():
    """Panels that give a steady share of a forecast that is itself out from day to day: what is learnt is nearer on the days after."""
    rng, learnt, given = random.Random(7), 0.0, 0.0
    for _ in range(200):
        true = rng.uniform(0.6, 1.2)
        day = lambda i: true * rng.lognormvariate(0, 0.3)      # noqa: E731
        pct = ft.learn(rows(42, day), "2027-01-04")["pct"] / 100
        learnt, given = learnt + abs(pct - true) / 200, given + abs(1 - true) / 200
    assert learnt < 0.06 < 0.12 < given, (learnt, given)


# ---------------------------------------------------------------- #1441

GO = parse_tariffs("Go; peak=0.30; cheap=0.10; window=00:30-05:30; export=0.15")[0]
FLUX = parse_tariffs("Flux; peak=0.25; cheap=0.15; window=02:00-05:00; dear=0.40; dear_window=16:00-19:00; export=0.05")[0]
CELLS = sv.Cells(10, 4, 10, 0.95)


def days(n=20, seed=3, sun=1.0):
    rng = random.Random(seed)
    out = {}
    for d in range(n):
        bright = rng.uniform(0.1, 1)
        out[(date(2026, 11, 1) + timedelta(days=d)).isoformat()] = {
            "load": [max(0.05, rng.gauss(0.25 if i < 14 else 0.4 if i < 34 else 0.7, 0.1)) for i in range(48)],
            "pv": [sun * bright * max(0.0, 1 - abs(i - 25) / 9) for i in range(48)]}
    return out


def test_the_replay_is_the_what_ifs_where_both_can_say():
    for tariff in (GO, FLUX):
        for pct in (0, 60, 100):
            data = days()
            got = simulate(data, tariff, 10, 4, 10, pct, one_way=0.95)["cost"]
            mine = sv.replay(data, tariff, CELLS, sv.Plan(pct))
            assert got == pytest.approx(mine, abs=0.006), (pct, got, mine)


def best_possible(data, tariff, c, steps=180):
    """The least any way of running the battery could have cost, knowing every day ahead: by dynamic programming over its charge."""
    from core.tariffs import day_rates
    rates, usable = [r for r, _ in day_rates(tariff)], c.kwh * (1 - c.reserve_pct / 100)
    unit, move = usable / steps, int(c.kw / 2 * c.one_way / (usable / steps)) + 2
    worth = [-(i * unit) * c.one_way * min(rates) for i in range(steps + 1)]
    for k in sorted(data, reverse=True):
        for i in range(47, -1, -1):
            net, new = data[k]["load"][i] - data[k]["pv"][i], []
            for s in range(steps + 1):
                low = None
                for t in range(max(0, s - move), min(steps, s + move) + 1):
                    d = (t - s) * unit
                    grid = net + (d / c.one_way if d > 0 else d * c.one_way)
                    x = grid * (rates[i] if grid > 0 else tariff["export"]) + worth[t]
                    low = x if low is None or x < low else low
                new.append(low)
            worth = new
    return worth[0]


@pytest.mark.parametrize("tariff", [GO, FLUX])
def test_no_plan_beats_the_best_there_could_be(tariff):
    data = days(4)
    least = best_possible(data, tariff, CELLS)
    nothing = sv.replay(data, tariff, sv.Cells(0, 0, 0, 0.95), sv.Plan())
    for pct in sv.LEVELS:
        for flags in ((a, b, e) for a in (0, 1) for b in (0, 1) for e in (0, 1)):
            cost = sv.replay(data, tariff, CELLS, sv.Plan(pct, *map(bool, flags)))
            assert least - 0.06 <= cost <= nothing + 1.5, (pct, flags, least, cost, nothing)       # (0.06: the steps of the dynamic programming)


def test_the_sums_of_the_replay():
    """By hand: 1 kWh an hour by day (05:30 to 00:30, 19 h), none at night; 10 kWh, of which 12.5 fill it and 8 come out."""
    day = {"load": [0.0 if 1 <= i < 11 else 0.5 for i in range(48)], "pv": [0.0] * 48}
    days = {f"2027-01-{d:02d}": day for d in range(1, 15)}
    t = parse_tariffs("Go; peak=0.30; cheap=0.10; window=00:30-05:30; export=0", True)[0]
    c = sv.Cells(10.0, 4.0, 0, 0.8)
    assert sv.replay(days, t, c, sv.Plan()) == pytest.approx(14 * 19 * 0.30)
    # filled each night with 12.5 kWh, which gives 8: 11 are bought by day
    full = sv.replay(days, t, c, sv.Plan(cheap_pct=100))
    assert full == pytest.approx(14 * (11 * 0.30 + 12.5 * 0.10), rel=0.01)
    late = {k: {**day, "load": [0.0] * 48} for k in days}                # nothing used: what is in it was there before, and is there after (#1460)
    assert sv.replay(late, t, c, sv.Plan(cheap_pct=100)) == 0
    got = sv.advise(days, t, c, sv.Plan())
    assert got["now"] == pytest.approx(19 * 0.30 * sv.MONTH, abs=0.01)
    top = next(r for r in got["rows"] if r["key"] == "cheap_pct")
    assert top["month"] == pytest.approx(got["now"] - full * sv.MONTH / 14, abs=0.01)


def test_which_settings_save_and_which_do_already():
    got = sv.advise(days(sun=0.3), GO, CELLS, sv.Plan())
    top = got["rows"][0]
    assert top["key"] == "cheap_pct" and not top["on"] and top["pct"] == 100 and top["month"] > 20 and {r["key"] for r in got["rows"]} == {"cheap_pct", "save_for_peak", "export_discharge"}
    assert got["best"]["cheap_pct"] == 100 and got["best"]["month"] >= top["month"] - 0.3 and not got["best"]["same"] and "hold_for_dearer" not in got["best"]
    now = sv.Plan(100)
    again = sv.advise(days(sun=0.3), GO, CELLS, now)
    row = next(r for r in again["rows"] if r["key"] == "cheap_pct")
    assert row["on"] and abs(row["month"] - top["month"]) < 0.02 and again["now"] < got["now"]
    sells = sv.advise(days(sun=0.3), GO, CELLS, sv.Plan(100, export_discharge=True))
    sold, off = (next(r for r in x["rows"] if r["key"] == "export_discharge") for x in (sells, again))
    assert sold["on"] and not off["on"] and abs(sold["month"] - off["month"]) < 0.02                   # on: saves already; off: would save
    three = sv.advise(days(sun=0.3), FLUX, sv.Cells(5, 4, 10, 0.95), sv.Plan(100))
    assert next(r for r in three["rows"] if r["key"] == "hold_for_dearer")["month"] > 1                # a small battery, kept for the peak hours
    flat = sv.advise(days(), parse_tariffs("Flat; peak=0.25")[0], CELLS, sv.Plan())
    assert flat["rows"] == [] and flat["best"] == {"cheap_pct": 0, "month": 0.0, "same": True}


def test_a_fuller_battery_that_costs_the_same_is_not_advised_against():
    """#1460: 44 kWh that lose a third, a house that needs half of them: 80 % was advised over 100 % for what was left in them at the end."""
    data = days(48, sun=0.0)
    t = parse_tariffs("Mine; peak=0.2886; cheap=0.1358; window=23:30-07:30; export=0", True)[0]
    c = sv.Cells(43.8, 12.7, 10, 0.82)
    assert sv.replay(data, t, c, sv.Plan(80)) == pytest.approx(sv.replay(data, t, c, sv.Plan(100)), abs=0.01)
    assert simulate(data, t, 43.8, 12.7, 10, 80, one_way=0.82) == pytest.approx(simulate(data, t, 43.8, 12.7, 10, 100, one_way=0.82), abs=0.02)
    now = sv.advise(data, t, c, sv.Plan(100))
    row = next(r for r in now["rows"] if r["key"] == "cheap_pct")
    assert row["on"] and row["pct"] == 100 and row["month"] > 10 and now["best"]["same"] and now["best"]["cheap_pct"] == 100
    new = sv.advise(data, t, c, sv.Plan(0))
    assert new["rows"][0]["pct"] == new["best"]["cheap_pct"] == 100 and new["rows"][0]["month"] == row["month"]      # as good as 80 %, and more in a power cut


def test_batteries_that_charge_by_a_schedule_of_their_own_are_seen_by_what_was_bought():
    data = days(20, sun=0.3)

    def lived(bought_dear):                                               # the grid as it was really read, in the dear hours and the cheap ones
        return {k: {**d, "imp": [bought_dear / 38 if not 1 <= i < 11 else 2.0 for i in range(48)], "exp": [0.0] * 48} for k, d in data.items()}
    without = sv._run(data, GO, CELLS, sv.Plan())[1] / 20
    with_it = sv._run(data, GO, CELLS, sv.Plan(100))[1] / 20
    assert without > with_it + 4
    assert sv.charged_by_itself(lived(with_it), GO, CELLS, sv.Plan()).cheap_pct == 100
    assert sv.charged_by_itself(lived(without), GO, CELLS, sv.Plan()).cheap_pct == 0
    assert sv.charged_by_itself(lived(sv._run(data, GO, CELLS, sv.Plan(50))[1] / 20), GO, CELLS, sv.Plan()).cheap_pct == 50
    assert sv.charged_by_itself(lived(with_it), GO, CELLS, sv.Plan(80)).cheap_pct == 80                # known: not guessed
    flat = parse_tariffs("Flat; peak=0.25")[0]
    assert sv.charged_by_itself(lived(0), flat, CELLS, sv.Plan()).cheap_pct == 0


def test_selling_only_where_it_pays_and_within_the_limit():
    data = days(sun=0.0)
    p, off = sv.Plan(100, export_discharge=True), sv.Plan(100)
    big = sv.Cells(40, 8, 10, 0.95)
    gain = sv.replay(data, GO, big, off) - sv.replay(data, GO, big, p)
    assert gain > 1
    assert 0 < sv.replay(data, GO, big, off) - sv.replay(data, GO, sv.Cells(40, 8, 10, 0.95, export_kw=0.2), p) < gain
    worn = sv.Cells(40, 8, 10, 0.95, wear=0.10)
    assert sv.replay(data, GO, worn, off) == sv.replay(data, GO, worn, p) > sv.replay(data, GO, big, off)
    port = {k: {**d, "port": [0.1] * 48} for k, d in data.items()}
    assert sv.replay(port, GO, CELLS, off) > sv.replay(data, GO, CELLS, off)


# ---------------------------------------------------------------- the settings

def test_the_settings():
    s = build(DEFAULTS)
    assert not any((s.dno_notify, s.dno_prepare, s.warn_prepare, s.outage_claim, s.forecast_learn, s.savings_check, s.free_entities, s.shed_entities))
    s = build({**DEFAULTS, **clean({"shed_entities": "switch.a, input_boolean.b,switch.a", "free_entity": "calendar.x", "dno_notify": "on"})})
    assert s.shed_entities == ("switch.a", "input_boolean.b") and s.free_entities == ("calendar.x",) and s.dno_notify
    for bad, why in (({"shed_entities": "light.a"}, "must be switches"), ({"shed_entities": ",".join(f"switch.s{i}" for i in range(31))}, "at most 30"),
                     ({"shed_entities": "fridge"}, "not a Home Assistant entity"), ({"free_entity": "calendar.x", "event_entity": "sensor.y, calendar.x"}, "its own entity")):
        with pytest.raises(SettingsError, match=why):
            clean(bad)
    clean({"free_entity": "calendar.x", "event_entity": "calendar.y"})
