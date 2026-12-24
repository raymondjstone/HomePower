"""The Anker app's schedules (#554): the cloud's answers read into weeks and the next 24 hours, each battery matched to its
site (core/anker_app.py), and the client (drivers/anker_cloud.py) against a fake web session: the password encrypted, the
token kept, renewed once when refused, and each kind of failure."""
import asyncio
import base64
import hashlib
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from core import anker_app as app
from hp.core import anker_app as happ
from hp.drivers import anker_cloud as A

LONDON = ZoneInfo("Europe/London")
ALL = [1, 2, 3, 4, 5, 6, 0]


def rng(kind, a, b, power, soc=None):
    return {"charging_type": kind, "start_time": a, "end_time": b, "power": power, **({} if soc is None else {"soc": soc})}


E5000 = {"mode_type": 3, "custom_rate_plan_info": {"is_smart_plug": 0, "custom_data_list": [{"index": 1, "week": ALL, "ranges": [
    rng(1, "00:00", "02:00", 1000), rng(1, "02:00", "07:30", 1550), rng(0, "07:30", "24:00", 0)]}]}}
X1 = {"main_sn": "x", "electricity_strategy": {"mode": 21, "custom_rate_plan_info": {"custom_data_list": [{"index": 1, "week": ALL, "ranges": [
    rng(2, "07:30", "24:00", 0, 0), rng(1, "00:00", "07:30", 2490, 98)]}]}}}
SITES = {"site_list": [
    {"site_id": "s1", "site_name": "Solarbank 4", "site_device_list": [{"device_model": "AE1X0", "device_sn": "DOCK0000000000001"},
                                                                       {"device_model": "AE103", "device_sn": "ae103sn0000000012"}]},
    {"site_id": "s2", "site_name": "House", "site_device_list": [{"device_model": "A5220", "device_sn": "PACK000000000001"},
                                                                 {"device_model": "A5102", "device_sn": "A5102SN000000001"}]},
    {"site_id": "", "site_name": "no id"}, "junk"]}


def test_both_kinds_of_schedule():
    p = app.solarbank_plan(E5000)
    assert p.mode == "custom" and p.custom and app.week_view(p) == [{"days": [0, 1, 2, 3, 4, 5, 6], "slots": [
        {"start": "00:00", "end": "02:00", "mode": "charge", "power_w": 1000, "soc": None},
        {"start": "02:00", "end": "07:30", "mode": "charge", "power_w": 1550, "soc": None},
        {"start": "07:30", "end": "24:00", "mode": "idle", "power_w": 0, "soc": None}]}]         # (0 W: its backup port is still fed)
    x = app.x1_plan(X1)
    assert x.custom and [(s.start_min, s.mode, s.power_w, s.soc) for s in x.days[0]] == [(0, "charge", 2490, 98), (450, "auto", 0, None)]


def test_days_modes_and_damaged_rows():
    p = app.solarbank_plan({"mode_type": 1, "custom_rate_plan_info": {"custom_data_list": [
        {"week": [0, 0, 7, None, "x"], "ranges": [rng(0, "17:00", "19:00", 800), rng(3, "19:00", "20:00", 0)]},
        {"week": [1], "ranges": [rng(1, "x", "02:00", 1), rng(1, "03:00", "02:00", 1), rng(9, "00:00", "02:00", 1), rng(None, "00:00", "02:00", 1),
                                 rng(1, "00:00", "25:00", 1), rng(1, "01:00", "02:00", "nan", 300), rng(1, "02:00", None, 1), "junk"]},
        {"week": None, "ranges": [rng(1, "00:00", "01:00", 1)]}, 5]}})
    assert p.mode == "self" and not p.custom
    assert app.week_view(p) == [{"days": [0], "slots": [{"start": "01:00", "end": "02:00", "mode": "charge", "power_w": 0, "soc": None}]},
                                {"days": [6], "slots": [{"start": "17:00", "end": "19:00", "mode": "discharge", "power_w": 800, "soc": None},
                                                        {"start": "19:00", "end": "20:00", "mode": "hold", "power_w": 0, "soc": None}]}]     # 0 = Sunday
    for junk in (None, [], {}, {"mode_type": True, "custom_rate_plan_info": {"custom_data_list": None}}, {"electricity_strategy": 1}):
        for read in (app.solarbank_plan, app.x1_plan):
            assert read(junk).mode == "other" and app.week_view(read(junk)) == []
    assert app.sites(None) == [] and app.sites({"site_list": 3}) == []


def test_every_mode_by_its_number():
    assert {n: app.x1_plan({"electricity_strategy": {"mode": n}}).mode for n in (0, 1, 2, 11, 16, 20, 21, 51, 52, 7, None, "x")} == {
        0: "self", 1: "tou", 2: "offgrid", 11: "bill", 16: "slots", 20: "smart", 21: "custom", 51: "tou", 52: "tou", 7: "other", None: "other", "x": "other"}
    assert [app.solarbank_plan({"mode_type": n}).mode for n in (1, 3, 4, 5, 7, 8, 9, 10, 12, 6, 0)] == [
        "self", "custom", "backup", "tou", "smart", "slots", "storm", "offgrid", "normal", "other", "other"]


def test_kept_over_a_restart():
    import json
    found = [app.Site("s1", "Home", [("AE103", "SN")], app.solarbank_plan(E5000)), app.Site("s2", "House", [("A5102", "X")], app.x1_plan(X1)),
             app.Site("s3", "Charger", []), app.Site("s4", "Cabin", [("A5102", "Y")], None, RATES)]
    saved = json.loads(json.dumps(app.pack(found)))
    assert app.unpack(saved) == found
    good = saved[0]
    assert app.unpack([{k: v for k, v in good.items() if k != "rates"}]) == found[:1]          # (saved before there were any)
    for bad in (None, 5, "x", [5], [{}], [{**good, "devices": [1]}], [{**good, "plan": {"mode": "custom", "days": [[]]}}],
                [{**good, "plan": {"mode": "custom", "days": [[[60, 30, "charge", 1, None]]] * 7}}], [{**good, "plan": {"mode": "custom", "days": [[[0, 30]]] * 7}}]):
        assert app.unpack(bad) == []


def rate(kind, day, a, b, buy, sell=None):
    return {"id": 1, "buy": buy, "sell": sell, "energy_unit": "kWh", "start_time_period": a, "end_time_period": b, "peak_type": kind, "day_type": day}


RATES = {"peak_sessions": [
    {"name": "Season1", "start_time": "2026-11-01 00:00:00", "end_time": "2026-03-01 00:00:00", "type": 2, "peak_valley_prices": [
        rate(4, 2, "07:00", "24:00", 0.28), rate(1, 2, "00:00", "07:00", "0.15"), rate(1, 1, "00:00", "07:00", "0.15"), rate(4, 1, "07:00", "24:00", 0.28)]},
    {"name": "Season2", "start_time": "2026-04-01 00:00:00", "end_time": "2026-10-01 00:00:00", "peak_valley_prices": [
        rate(2, 2, "00:00", "16:00", None, 0.1), rate(3, 1, "00:00", "24:00", "x", True), rate(9, 1, "00:00", "24:00", 1), rate(1, 3, "00:00", "24:00", 1),
        rate(1, 2, "24:00", "04:00", 1), rate(1, 2, None, "04:00", 1), rate(1, 2, "01:00", "", 1), rate(None, 2, "01:00", "02:00", 1)]},
    {"name": "bad months", "start_time": "2026-13-01", "end_time": None}, {"name": "one", "start_time": "2026-01-01", "end_time": None},
    {"name": "empty", "start_time": "2026-01-01", "end_time": "2026-12-01", "peak_valley_prices": None}, 5], "nem_plan_info": None}


def test_the_x1s_rate_plan():
    winter, summer = app.rates_view(RATES, 12)
    assert winter == {"name": "Season1", "from": 11, "to": 3, "now": True, "groups": [{"days": [0, 1, 2, 3, 4, 5, 6], "periods": [      # (over New Year)
        {"start": "00:00", "end": "07:00", "rate": "super_off_peak", "buy": 0.15, "sell": None},
        {"start": "07:00", "end": "24:00", "rate": "peak", "buy": 0.28, "sell": None}]}]}
    assert summer["now"] is False and [(g["days"], [(p["rate"], p["buy"], p["sell"]) for p in g["periods"]]) for g in summer["groups"]] == [
        ([0, 1, 2, 3, 4], [("off_peak", None, 0.1)]), ([5, 6], [("mid_peak", None, None)])]                  # day_type 2: weekdays
    assert [[s["now"] for s in app.rates_view(RATES, m)] for m in (1, 3, 4, 10, 11)] == [[True, False], [True, False], [False, True], [False, True], [True, False]]
    nan = {"peak_sessions": [{"start_time": "2026-01-01", "end_time": "2026-12-01", "peak_valley_prices": [rate(2, 1, "00:00", "24:00", float("nan"))]}]}
    assert app.rates_view(nan, 5)[0]["groups"][0]["periods"][0]["buy"] is None
    assert app.rates_view(None, 5) == [] and app.rates_view({"peak_sessions": 3}, 5) == []
    # an end of 00:00 is midnight; one through midnight is its two parts of the day; a start of 24:00 is nothing (#627)
    def periods(*rows):
        got = app.rates_view({"peak_sessions": [{"start_time": "2026-01-01", "end_time": "2026-12-01", "peak_valley_prices": list(rows)}]}, 5)
        return [(p["start"], p["end"], p["rate"]) for p in got[0]["groups"][0]["periods"]] if got else []
    assert periods(rate(4, 2, "07:00", "00:00", 0.3), rate(1, 2, "00:00", "07:00", 0.1)) == [("00:00", "07:00", "super_off_peak"), ("07:00", "24:00", "peak")]
    assert periods(rate(2, 2, "22:00", "06:00", 0.1), rate(4, 2, "06:00", "22:00", 0.3)) == [
        ("00:00", "06:00", "off_peak"), ("06:00", "22:00", "peak"), ("22:00", "24:00", "off_peak")]
    assert periods(rate(2, 2, "00:00", "00:00", 0.1)) == [("00:00", "24:00", "off_peak")] and periods(rate(2, 2, "24:00", "24:00", 0.1)) == []
    assert periods(rate(2, 2, "24:00", "06:00", 0.1)) == [] and periods(rate(2, 2, "07:00", "07:00", 0.1)) == [("00:00", "07:00", "off_peak"), ("07:00", "24:00", "off_peak")]


def test_the_x1s_rates_as_todays_prices():
    """#636: the buying price of each half-hour today, from the season in force and today's day group."""
    from datetime import date
    winter = app.rate_slots(RATES, date(2026, 12, 18))
    assert winter == [0.15] * 14 + [0.28] * 34
    # summer: weekdays have a period with no buying price, weekends one whose price is not a number: no price for today
    assert app.rate_slots(RATES, date(2026, 6, 15)) is None and app.rate_slots(RATES, date(2026, 6, 13)) is None
    assert app.rate_slots(None, date(2026, 6, 15)) is None
    part = {"peak_sessions": [{"start_time": "2026-01-01", "end_time": "2026-12-01", "peak_valley_prices": [rate(2, 2, "01:00", "02:00", 0.1)]}]}
    assert app.rate_slots(part, date(2026, 12, 14)) == [None] * 2 + [0.1] * 2 + [None] * 44     # (a Monday)
    assert app.rate_slots(part, date(2026, 12, 13)) is None                                       # (a Sunday: no weekend periods)


def frame_answer(status, cmd=b"\x08\x5e"):
    data = b"\xff\x09\x0e\x00\x03\x01\x0f" + cmd + bytes([status]) + b"\xa1\x01\x32\x00"
    return json.dumps({"head": {"cmd": 16}, "payload": json.dumps({"device_sn": "SN", "data": base64.b64encode(data).decode()})}).encode()


def test_the_e5000s_own_answer():
    """#637: frame 0x085e from the battery, its status byte."""
    assert app.e5000_answer(frame_answer(0)) == 0 and app.e5000_answer(frame_answer(4)) == 4
    assert app.e5000_answer(frame_answer(0, b"\x08\x57")) is None
    for other in (b"junk", b"[]", b"{}", b'{"payload": 5}', b'{"payload": "{\\"data\\": \\"!!\\"}"}', json.dumps({"payload": json.dumps({"data": "AAA="})}).encode()):
        assert app.e5000_answer(other) is None, other


WEEK = [0, 1, 2, 3, 4, 5, 6]
LIM = {"charge": 2500, "discharge": 2000}


def sl(a, b, mode, power=0, soc=None):
    return {"start": a, "end": b, "mode": mode, "power_w": power, "soc": soc}


def edit(*groups, was=None, mode=None, info=None):
    """A Schedules-tab request: the week as it was shown (else as E5000 has it) and the week wanted."""
    plan = app.solarbank_plan(E5000) if info is None else info
    return {"was": app.week_view(plan) if was is None else was, "week": [{"days": d, "slots": s} for d, s in groups], **({"mode": mode} if mode else {})}


def test_a_week_set():
    info = E5000["custom_rate_plan_info"]

    def got(*groups, **kw):
        new = app.set_week(info, [{"days": d, "slots": s} for d, s in groups], LIM, **kw)
        return [(r["week"], [(x["charging_type"], x["start_time"], x["end_time"], x["power"]) for x in r["ranges"]]) for r in new["custom_data_list"]]
    # slots added, changed, of every kind; the days as the app writes them (0 = Sunday, Monday first); the rest of the plan kept
    assert got((WEEK, [sl("00:00", "02:00", "charge", 1000), sl("17:00", "19:00", "discharge", 800), sl("19:00", "00:00", "hold")])) == [
        (ALL, [(1, "00:00", "02:00", 1000), (0, "17:00", "19:00", 800), (3, "19:00", "24:00", 0)])]
    assert got(([0, 1, 2, 3, 4], [sl("02:00", "05:00", "auto")]), ([5, 6], [sl("09:00", "12:00", "idle", 400)]), ([], [])) == [
        ([1, 2, 3, 4, 5], [(2, "02:00", "05:00", 0)]), ([6, 0], [(0, "09:00", "12:00", 0)])]
    new = app.set_week(info, [{"days": WEEK, "slots": [sl("00:00", "02:00", "charge", 1000)]}], LIM)
    assert new["is_smart_plug"] == 0 and new["custom_data_list"][0]["index"] == 1 and info["custom_data_list"][0]["ranges"][1]["power"] == 1550
    # a slot as it was keeps what else the cloud gave with it, and a row for the same days keeps its own extras
    extra = {"custom_data_list": [{"index": 7, "week": ALL, "x": 1, "ranges": [{**rng(1, "00:00", "02:00", 1000), "y": 2}]}]}
    row = app.set_week(extra, [{"days": WEEK, "slots": [sl("00:00", "02:00", "charge", 1000), sl("03:00", "04:00", "auto")]}], LIM)["custom_data_list"][0]
    assert row["x"] == 1 and row["index"] == 1 and row["ranges"][0]["y"] == 2 and "y" not in row["ranges"][1]
    two = {"custom_data_list": [{"week": [1, 2, 3, 4, 5], "x": "weekdays", "ranges": []}, {"week": [6, 0], "x": "weekend", "ranges": []}]}
    rows = app.set_week(two, [{"days": [5, 6], "slots": [sl("00:00", "01:00", "auto")]}, {"days": [0, 1, 2, 3, 4], "slots": [sl("01:00", "02:00", "auto")]},
                              {"days": [], "slots": []}], LIM)["custom_data_list"]
    assert [(r["week"], r["x"]) for r in rows] == [([1, 2, 3, 4, 5], "weekdays"), ([6, 0], "weekend")], "each row matched by its days"
    for week, why in (([{"days": WEEK, "slots": [sl("02:15", "03:00", "auto")]}], "half hour"), ([{"days": WEEK, "slots": [sl("x", "03:00", "auto")]}], "a start"), ([{"days": WEEK, "slots": [sl("-0:30", "03:00", "auto")]}], "a start"),
                      ([{"days": WEEK, "slots": [sl("03:00", "02:00", "auto")]}], "end after it starts"), ([{"days": WEEK, "slots": [sl("02:00", "03:00", "fly")]}], "what each slot does"),
                      ([{"days": WEEK, "slots": [sl("02:00", "03:00", "charge", 2501)]}], "from 1 to 2500 W for each charging"),
                      ([{"days": WEEK, "slots": [sl("02:00", "03:00", "discharge", 2001)]}], "from 1 to 2000 W for each discharging"),
                      ([{"days": WEEK, "slots": [sl("02:00", "03:00", "charge")]}], "from 1 to 2500"),
                      ([{"days": WEEK, "slots": [sl("02:00", "04:00", "auto"), sl("03:00", "05:00", "auto")]}], "overlap"),
                      ([{"days": WEEK, "slots": [sl(f"0{n}:00", f"0{n}:30", "auto") for n in range(4)]}], "up to 3 slots"),
                      ([{"days": [], "slots": [sl("02:00", "03:00", "auto")]}], "choose the days"),
                      ([{"days": [0, 1], "slots": [sl("02:00", "03:00", "auto")]}, {"days": [1], "slots": [sl("02:00", "03:00", "auto")]}], "two groups"),
                      ([{"days": [0, 1, 2, 3, 4], "slots": [sl("02:00", "03:00", "auto")]}, {"days": [5, 6], "slots": []}], "has no slots: add a slot"),
                      ([{"days": [0, 1, 2, 3, 4], "slots": [sl("02:00", "03:00", "auto")]}, {"days": [5], "slots": []}], "has no slots"),
                      ([{"days": [0, 1, 2, 3, 4], "slots": [sl("02:00", "03:00", "auto")]}, {"days": [], "slots": []}], "tick every day"),
                      ([{"days": [0, 1, 2, 3, 4, 5], "slots": [sl("02:00", "03:00", "auto")]}, {"days": [5], "slots": []}], "tick every day"),
                      ([{"days": WEEK, "slots": []}], "at least one slot"), ([], "at least one slot"), (None, "not a week"), ([{}] * 8, "not a week")):
        with pytest.raises(ValueError, match=why):
            app.set_week(info, week, LIM)
    # days outside 0-6 and junk are left out; a battery with no limits of its own known takes SLOT_MAX_W
    with pytest.raises(ValueError, match="from 1 to 2500"):
        app.set_week(info, [{"days": [0, 9, "x"], "slots": [sl("00:00", "01:00", "charge", 5000)]}], LIM)
    assert app.set_week(None, [{"days": [0, 9, "x", 1, 2, 3, 4, 5, 6], "slots": [sl("00:00", "01:00", "charge", 5000)]}], {})["custom_data_list"][0]["week"] == ALL


def test_an_x1_week_set():
    def ranges(*slots, days=WEEK, **kw):
        return app.set_week(x1_info(), [{"days": days, "slots": list(slots)}], {"charge": 6000}, 500, x1=True)["custom_data_list"][0]["ranges"]
    # any minute; the soc it is given (0 on a self-consumption slot, as the cloud has it); a slot as it was is kept as it came
    assert ranges(sl("00:00", "02:00", "charge", 2000, 98), sl("02:00", "07:15", "charge", 2400, 95), sl("07:15", "00:00", "auto")) == [
        rng(1, "00:00", "02:00", 2000, 98), rng(1, "02:00", "07:15", 2400, 95), rng(2, "07:15", "24:00", 0, 0)]
    assert len(ranges(*[sl(f"{n // 60:02d}:{n % 60:02d}", f"{(n + 1) // 60:02d}:{(n + 1) % 60:02d}", "auto") for n in range(24)])) == 24
    for slots, kw, why in (([sl("00:00", "01:00", "charge", 499, 90)], {}, "from 500 to 6000"), ([sl("00:00", "01:00", "charge", 900)], {}, "level to charge to"),
                           ([sl("00:00", "01:00", "charge", 900, 101)], {}, "level to charge to"), ([sl("00:00", "01:00", "discharge", 900)], {}, "only be set in the Anker app"),
                           ([sl("00:00", "01:00", "hold")], {}, "only be set in the Anker app"), ([sl("00:00", "01:00", "auto")], {"days": [0, 1]}, "same every day"),
                           ([sl(f"{n // 60:02d}:{n % 60:02d}", f"{(n + 1) // 60:02d}:{(n + 1) % 60:02d}", "auto") for n in range(25)], {}, "up to 24")):
        with pytest.raises(ValueError, match=why):
            ranges(*slots, **kw)
    with pytest.raises(ValueError, match="same every day"):
        app.set_week(x1_info(), [{"days": [0], "slots": [sl("00:00", "01:00", "auto")]}, {"days": [1, 2, 3, 4, 5, 6], "slots": [sl("00:00", "01:00", "auto")]}], {}, x1=True)


def test_a_week_is_saved_and_read_back(monkeypatch):
    waits = []

    async def sleep(s):
        waits.append(s)
    monkeypatch.setattr(A.asyncio, "sleep", sleep)

    def site(model="AE103"):
        return happ.Site("s1", "Home", [(model, "SN")])
    auth = {"token": "t", "gtoken": "g", "expires": time.time() + 9e6}
    week = [(WEEK, [sl("00:00", "02:00", "charge", 900), sl("02:00", "07:30", "hold")])]
    new = {**E5000, "custom_rate_plan_info": happ.set_week(E5000["custom_rate_plan_info"], [{"days": d, "slots": s} for d, s in week], LIM)}

    async def go(*answers, what=None, s=None):
        ses, s = Session(*answers), s or site()
        waits.clear()
        await A.AnkerCloud(ses, "m", "p", auth=dict(auth)).set_week(s, what or edit(*week), LIM)
        return ses, s

    async def run():
        full = {**E5000, "sub_mode": {"battery_reserve": 5}, "is_off_grid": False, "use_time": None}
        ses, s = await go(ok(full), ok({}), ok(E5000), ok(new))
        assert [u.rsplit("/", 1)[1] for u, _ in ses.asked] == ["get_ems_mode", "set_ems_mode", "get_ems_mode", "get_ems_mode"] and waits == [A.SHOWN_WAIT_S]
        assert ses.asked[1][1]["json"] == {"identifier_id": "s1", "scenario_type": 2, "region_type": 2, "mode_type": 3, "is_off_grid": False,
            "sub_mode": {"battery_reserve": 5}, "battery_reserve": 5, "use_time": [], "custom_rate_plan_info": new["custom_rate_plan_info"],
            "last_mode_type": 3, "enable_notify_device": True}
        assert s.plan == happ.solarbank_plan(new)
        # switched to self-consumption, the week as it was: the mode alone changes, the one it was in goes as the last one
        selfish = {**E5000, "mode_type": 1}
        same = [(WEEK, [sl("00:00", "02:00", "charge", 1000), sl("02:00", "07:30", "charge", 1550), sl("07:30", "00:00", "idle")])]
        ses, s = await go(ok(E5000), ok({}), ok(selfish), what=edit(*same, mode="self"))
        assert ses.asked[1][1]["json"]["mode_type"] == 1 and ses.asked[1][1]["json"]["last_mode_type"] == 3 and s.plan.mode == "self"
        # and back to custom from self-consumption
        ses, s = await go(ok(selfish), ok({}), ok(E5000), what=edit(*same, mode="custom", info=happ.solarbank_plan(selfish)))
        assert ses.asked[1][1]["json"]["mode_type"] == 3 and ses.asked[1][1]["json"]["last_mode_type"] == 1
        # nothing changed: nothing sent
        ses, _ = await go(ok(E5000), what=edit(*same))
        assert len(ses.asked) == 1
        # changed in the app meanwhile, in another mode by now, or another model: nothing sent
        with pytest.raises(ValueError, match="changed in the Anker app meanwhile"):
            await go(ok(E5000), what=edit(*week, was=[]))
        for got, s in (({**E5000, "mode_type": 7}, site()), (E5000, site("AE1X0"))):
            with pytest.raises(ValueError, match="another mode"):
                await go(ok(got), s=s)
        # taken, but never shown
        with pytest.raises(happ.AnkerError, match="does not show it"):
            await go(ok(E5000), ok({}), *[ok(E5000)] * A.SHOWN_TRIES)
        assert len(waits) == A.SHOWN_TRIES - 1
    asyncio.run(run())


def test_an_e5000s_own_answer_heard_while_saving(monkeypatch):
    """#637: with the check on, the battery's 0x085e is listened for during the cloud save; refused is said, silence is not."""
    async def sleep(s):
        pass
    monkeypatch.setattr(A.asyncio, "sleep", sleep)
    now = [1000.0]
    monkeypatch.setattr(A.time, "monotonic", lambda: now[0])
    week = [(WEEK, [sl("00:00", "02:00", "charge", 900), sl("02:00", "07:30", "hold")])]
    new = {**E5000, "custom_rate_plan_info": happ.set_week(E5000["custom_rate_plan_info"], [{"days": d, "slots": s} for d, s in week], LIM)}

    class Link:
        def __init__(self, replies):
            self.replies, self.topics = list(replies), []

        async def subscribe(self, topics):
            self.topics += topics

        async def recv(self, timeout):
            r = self.replies.pop(0) if self.replies else None
            if isinstance(r, Exception):
                raise r
            if r is None:
                now[0] += timeout
            return None if r is None else ("dt/x", r)

    async def go(answers, replies=(), broken=None):
        ses, link = Session(*answers), Link(replies)

        @asynccontextmanager
        async def connect(mqtt):
            if broken:
                raise broken
            yield link
        s = happ.Site("s1", "Home", [("A5220", "PACK"), ("AE103", "SN")])
        await A.AnkerCloud(ses, "m", "p", auth={"token": "t", "gtoken": "g", "expires": time.time() + 9e6}, connect=connect).set_week(s, edit(*week), LIM, check=True)
        return ses, link

    async def run():
        ses, link = await go([ok(E5000), ok(INFO), ok({}), ok(new)], [b"telemetry", frame_answer(0)])
        assert [u.rsplit("/", 1)[1] for u, _ in ses.asked] == ["get_ems_mode", "get_user_mqtt_info", "set_ems_mode", "get_ems_mode"]
        assert link.topics == ["dt/anker_power/AE103/SN/#"]
        with pytest.raises(happ.AnkerError, match="battery refused it"):
            await go([ok(E5000), ok(INFO), ok({})], [frame_answer(4)])
        # silence, a dropped connection, no way to listen or listening refused: saved all the same, as without the check
        for answers, replies, broken in (([ok(INFO)], [], None), ([ok(INFO)], [ConnectionError("x")], None),
                                         ([ok({**INFO, "private_key": ""})], [], None), ([Resp(500, {})], [], None), ([ok(INFO)], [], OSError("tls"))):
            ses, link = await go([ok(E5000), *answers, ok({}), ok(new)], replies, broken)
            assert ses.asked[-2][0].endswith("set_ems_mode")
    asyncio.run(run())


X1_NOW = {"main_sn": "x", "electricity_strategy": {"mode": 21, "min_charge_discharge_power": 500, "custom_rate_plan_info": {"custom_data_list": [
    {"index": 1, "week": ALL, "ranges": [rng(1, "00:00", "02:00", 2000, 98), rng(1, "02:00", "07:30", 2490, 98), rng(2, "07:30", "24:00", 0, 0)]}]}}}


def x1_info(now=X1_NOW):
    return now["electricity_strategy"]["custom_rate_plan_info"]


def test_the_x1s_plan_as_it_is_sent():
    # byte for byte what Anker's cloud sent for this plan on 16 December 2026
    assert base64.b64encode(app.ems_self(x1_info())).decode() == "oQEiogIBAaMDAX8DpBoAAQAAAgBi0AcAAAECAAceYroJAAACBx4YAA=="
    day = x1_info()["custom_data_list"][0]
    for rows, why in (([], "every day"), ([day, day], "every day"), ([{**day, "week": [1, 2]}], "every day"), ([{**day, "week": None}], "every day"),
                      ([{**day, "ranges": [rng(0, "00:00", "24:00", 500)]}], "other slots"), ([{**day, "ranges": [rng(1, "00:00", "24:00", 500)]}], "other slots"),
                      ([{**day, "ranges": [rng(1, "x", "24:00", 500)]}], "other slots"), ([{**day, "ranges": [rng(2, "00:00", "24:00", 0)] * 60}], "too many")):
        with pytest.raises(ValueError, match=why):
            app.ems_self({"custom_data_list": rows})
    sent = json.loads(app.x1_request({"app_name": "a", "user_id": "u", "certificate_id": "c"}, "A5102", "SN", b"plan", 21, "mid", "ses", 5))
    body = json.loads(sent["payload"])
    trans = json.loads(base64.b64decode(body["trans"]))
    assert sent["head"]["cmd"] == 9 and sent["head"]["client_id"] == "android-a-u-c" and sent["head"]["device_pn"] == "A5102" and body["account_id"] == "u"
    assert trans["cmdId"] == 33 and trans["messageId"] == "mid" and trans["config"] == {"ems_self": base64.b64encode(b"plan").decode(), "m": 21} and trans["sn"] == "SN"
    assert app.x1_answer(answer("mid", True), "mid") is True and app.x1_answer(answer("mid", False), "mid") is False
    for other in (answer("another", True), b"junk", b"[]", b"{}", b'{"payload": "5"}', b'{"payload": "{\\"trans\\": 5}"}', b'{"payload": 5}'):
        assert app.x1_answer(other, "mid") is None
    # which plans can be changed from HomePower
    def can(info, mode=21):
        return app.Site("i", "n", [("A5102", "S")], app.x1_plan({"electricity_strategy": {"mode": mode, "custom_rate_plan_info": info}})).editable
    # (any plan of its custom mode: it is replaced by one the X1 can be sent, set_week checks that)
    assert can(x1_info()) and can({}) and can({"custom_data_list": [{**day, "week": [1]}]}) and not can(x1_info(), 20)
    assert not app.Site("i", "n", [("AE103", "S")]).editable


def answer(mid, result):
    trans = base64.b64encode(json.dumps({"localTime": "x", "messageId": mid, "result": result}).encode()).decode()
    return json.dumps({"head": {}, "payload": json.dumps({"trans": trans})}).encode()


INFO = {"endpoint_addr": "mqtt.example", "app_name": "anker_power", "user_id": "u", "thing_name": "t", "certificate_id": "c",
        "aws_root_ca1_pem": "ca", "certificate_pem": "cert", "private_key": "key"}


def test_an_x1_is_told_then_saved(monkeypatch):
    waits, sent = [], []

    async def sleep(s):
        waits.append(s)
    monkeypatch.setattr(A.asyncio, "sleep", sleep)
    new = json.loads(json.dumps(X1_NOW))
    want = [(WEEK, [sl("00:00", "02:00", "charge", 2000, 98), sl("02:00", "07:15", "charge", 2400, 95), sl("07:15", "00:00", "auto")])]
    new["electricity_strategy"]["custom_rate_plan_info"] = happ.set_week(x1_info(), [{"days": d, "slots": s} for d, s in want], {"charge": 6000}, 500, x1=True)
    was = happ.week_view(happ.x1_plan(X1_NOW))

    class Link:
        def __init__(self, replies):
            self.replies, self.topics = list(replies), []

        async def subscribe(self, topics):
            self.topics += topics

        async def publish(self, topic, payload):
            sent.append((topic, json.loads(base64.b64decode(json.loads(json.loads(payload)["payload"])["trans"]))))

        async def recv(self, timeout):
            r = self.replies.pop(0) if self.replies else None
            if isinstance(r, Exception):
                raise r
            if r is None:
                now[0] += timeout
                return None
            return "dt/x", r if isinstance(r, bytes) else answer(sent[-1][1]["messageId"], r)
    now = [1000.0]
    monkeypatch.setattr(A.time, "monotonic", lambda: now[0])

    async def go(answers, replies=(), what=None, s=None):
        ses, link = Session(*answers), Link(replies)

        @asynccontextmanager
        async def connect(mqtt):
            assert mqtt == INFO
            yield link
        waits.clear()
        sent.clear()
        s = s or happ.Site("s2", "House", [("A5220", "PACK"), ("A5102", "SN")])
        await A.AnkerCloud(ses, "m", "p", auth={"token": "t", "gtoken": "g", "expires": time.time() + 9e6}, connect=connect).set_week(s, what or edit(*want, was=was), {"charge": 6000})
        return ses, s, link

    async def run():
        ses, s, link = await go([ok(X1_NOW), ok(INFO), ok({}), ok(X1_NOW), ok(new)], [b"telemetry", True])
        assert [u.rsplit("/", 1)[1] for u, _ in ses.asked] == ["get_device_command", "get_user_mqtt_info", "device_command", "get_device_command", "get_device_command"]
        assert link.topics == ["dt/anker_power/A5102/SN/#"] and [t for t, _ in sent] == ["cmd/anker_power/A5102/SN/req"] and sent[0][1]["config"]["m"] == 21
        assert base64.b64decode(sent[0][1]["config"]["ems_self"]) == happ.ems_self(new["electricity_strategy"]["custom_rate_plan_info"])
        body = ses.asked[2][1]["json"]
        assert body["electricity_strategy"] == {"mode": 21, "custom_rate_plan_info": new["electricity_strategy"]["custom_rate_plan_info"]}
        assert body["main_sn"] == "SN" and body["utility_rate_plan"] is None and len(body["time"]) == 19 and body["time"][10] == " "
        assert s.plan == happ.x1_plan(new)
        # "no" once (it was busy): asked again, as a new message
        _, _, _ = await go([ok(X1_NOW), ok(INFO), ok({}), ok(new)], [False, True])
        assert waits == [A.AGAIN_S] and len({t["messageId"] for _, t in sent}) == 2
        # refused, silent or out of reach: nothing is saved in the cloud
        for replies, why in (([False, False], "refused the change"), ([], "did not answer"), ([False], "did not answer"), ([ConnectionError("x")], "could not reach the X1")):
            with pytest.raises(happ.AnkerError, match=why):
                await go([ok(X1_NOW), ok(INFO)], replies)
        with pytest.raises(happ.AnkerError, match="no way to reach"):
            await go([ok(X1_NOW), ok({**INFO, "private_key": ""})])
        assert not sent
        # the X1 has it, the cloud does not take it: said so
        with pytest.raises(happ.AnkerError, match="the X1 has the change"):
            await go([ok(X1_NOW), ok(INFO), Resp(400, {})], [True])
        # nothing to change, or no longer a plan HomePower can change: nothing sent
        ses, _, _ = await go([ok(X1_NOW)], what={"was": was, "week": was})
        assert len(ses.asked) == 1
        for got in ({"electricity_strategy": 5}, {"electricity_strategy": {**X1_NOW["electricity_strategy"], "mode": 20}}):
            with pytest.raises(ValueError, match="no longer has the X1 in its custom mode"):
                await go([ok(got)])
        with pytest.raises(ValueError, match="changed in the Anker app meanwhile"):
            await go([ok(X1_NOW)], what=edit(*want, was=[]))
        with pytest.raises(ValueError, match="from 500 to 6000"):                 # (the X1's least, as its cloud gives it)
            await go([ok(X1_NOW)], what=edit((WEEK, [sl("00:00", "01:00", "charge", 499, 90)]), was=was))
        assert not sent
    asyncio.run(run())

def test_the_certificate_for_ankers_mqtt(monkeypatch):
    import os
    import ssl
    import sys
    from types import SimpleNamespace
    seen = {}

    class Ctx:
        def load_cert_chain(self, name):
            with open(name, encoding="utf-8") as f:
                seen["file"], seen["text"] = name, f.read()
    monkeypatch.setattr(ssl, "create_default_context", lambda cadata=None: seen.update(ca=cadata) or Ctx())

    class Client:
        def __init__(self, host, port, **kw):
            seen.update(host=host, port=port, **kw)
            self.messages = self

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(60)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            seen["closed"] = True
    monkeypatch.setitem(sys.modules, "aiomqtt", SimpleNamespace(Client=Client))

    async def run():
        async with A.mqtt_link(INFO) as link:
            assert link.client.messages is link.client
    asyncio.run(run())
    assert seen["ca"] == "ca" and seen["text"] == "cert\nkey\n" and seen["host"] == "mqtt.example" and seen["port"] == 8883
    assert seen["identifier"].startswith("t_") and seen["closed"] and not os.path.exists(seen["file"]), "the key is not left on disk"


def test_the_next_24_hours():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    got = app.segments(app.solarbank_plan(E5000), now, 24, LONDON)
    assert [(g["start"][:16], g["end"][:16], g["mode"]) for g in got] == [
        ("2026-12-16T07:30", "2026-12-17T00:00", "idle"), ("2026-12-17T00:00", "2026-12-17T02:00", "charge"),
        ("2026-12-17T02:00", "2026-12-17T07:30", "charge"), ("2026-12-17T07:30", "2026-12-18T00:00", "idle")]
    # times to the minute; a level of 0 is none set; a slot of no length is not one
    odd = app.solarbank_plan({"mode_type": 3, "custom_rate_plan_info": {"custom_data_list": [{"week": ALL, "ranges": [
        {**rng(1, "01:15", "02:45", 900), "soc": 0}, rng(1, "03:00", "03:00", 900)]}]}})
    assert [(s.start_min, s.end_min, s.soc) for s in odd.days[0]] == [(75, 165, None)]
    # the night the clocks go forward: a slot from 01:30 starts at the jump (02:00), one wholly in the skipped hour is not there
    spring = app.solarbank_plan({"mode_type": 3, "custom_rate_plan_info": {"custom_data_list": [{"week": ALL, "ranges": [
        rng(1, "01:00", "01:30", 900), rng(1, "01:30", "05:00", 800)]}]}})
    eve = datetime(2026, 3, 28, 22, 0, tzinfo=LONDON)
    assert [(g["start"], g["end"][11:16], g["power_w"]) for g in app.segments(spring, eve, 12, LONDON)] == [("2026-03-29T02:00:00+01:00", "05:00", 800)]
    # the same thing on both sides of midnight, or split by the app, is one: 23:00-02:00 here
    late = app.solarbank_plan({"mode_type": 3, "custom_rate_plan_info": {"custom_data_list": [{"week": ALL, "ranges": [
        rng(1, "00:00", "01:00", 900), rng(1, "01:00", "02:00", 900), rng(1, "02:00", "03:00", 800), rng(1, "23:00", "24:00", 900)]}]}})
    assert [(g["start"][11:16], g["end"][11:16], g["power_w"]) for g in app.segments(late, now, 14, LONDON)] == [("23:00", "02:00", 900)]
    # in another mode the app's schedule is not followed: nothing on the timeline
    assert app.segments(app.solarbank_plan({**E5000, "mode_type": 7}), now, 24, LONDON) == []
    # the night the clocks go forward: 00:00-02:00 is one hour long
    night = app.segments(app.solarbank_plan(E5000), datetime(2027, 3, 27, 23, 0, tzinfo=timezone.utc), 4, LONDON)
    a, b = (datetime.fromisoformat(night[1][k]) for k in ("start", "end"))
    assert b.astimezone(timezone.utc) - a.astimezone(timezone.utc) == timedelta(hours=1)


def dev(did, kind, serial=None, driver="anker_modbus"):
    return {"device_id": did, "kind": kind, "driver": driver, "connection": {"host": "h", **({"serial": serial} if serial else {})}}


def test_batteries_matched_to_their_sites():
    found = app.sites(SITES)
    assert [(s.name, s.x1, s.model) for s in found] == [("Solarbank 4", False, "Solarbank 4 E5000 Pro"), ("House", True, "X1")]
    # the E5000 Pro gives only the first 16 characters of its serial over Modbus
    e, x = dev("e", "anker_e5000_pro", "AE103SN000000001"), dev("x", "anker_x1", "a5102sn000000001")
    eco = {"device_id": "eco", "kind": "ecoflow", "driver": "ecoflow_stream", "connection": {"sn": "AE103SN000000001"}}
    assert app.match([e, x, eco], found) == {"e": 0, "x": 1}
    # no serial saved: the only one of its kind
    assert app.match([dev("e", "anker_e5000_pro"), dev("x", "anker_x1")], found) == {"e": 0, "x": 1}
    assert app.match([e, dev("x", "anker_x1")], found) == {"e": 0, "x": 1}
    # two of a kind with no serial, or another battery's serial: not guessed
    assert app.match([dev("a", "anker_e5000_pro"), dev("b", "anker_xe")], found) == {}
    assert app.match([dev("e", "anker_e5000_pro", "AE103SN999999999"), dev("s", "anker_xe", "AE103")], found) == {}
    assert app.is_anker({"kind": "anker_solarbank_cloud"}) and not app.is_anker(eco) and app.Site("i", "n", []).model == ""


# ------------------------------------------------------------------ the client

class Resp:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def json(self, content_type=None):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Session:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def post(self, url, **kw):
        self.asked.append((url, kw))
        a = self.answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        return a


def ok(data):
    return Resp(200, {"code": 0, "msg": "success!", "data": data})


def login_ok(token="t1", **kw):
    return ok({"auth_token": token, "user_id": "u1", "token_expires_at": time.time() + 30 * 86400, **kw})


def test_the_password_is_sent_encrypted(monkeypatch):
    from cryptography.hazmat.primitives import padding, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    assert len(bytes.fromhex(A.ANKER_PUBLIC_KEY)) == 65
    A.encrypt_password("x")                                     # (Anker's real key is a point on the curve)
    server = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr(A, "ANKER_PUBLIC_KEY", server.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint).hex())
    public, sealed = A.encrypt_password("pässwörd & more than sixteen")
    key = server.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(public)))
    dec, unpad = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor(), padding.PKCS7(128).unpadder()
    raw = unpad.update(dec.update(base64.b64decode(sealed)) + dec.finalize()) + unpad.finalize()
    assert raw.decode() == "pässwörd & more than sixteen"


def test_logs_in_once_and_reads_each_site():
    async def go():
        kept = []
        s = Session(login_ok(), ok(SITES), ok(E5000), ok(X1))
        c = A.AnkerCloud(s, "me@example.com", "hunter2", offset_s=-5400, on_auth=kept.append)
        got = await c.sites()
        assert [x.plan.days[0][0].power_w for x in got] == [1000, 2490]
        (u0, k0), _, (u2, k2), (u3, k3) = s.asked
        assert u0 == happ.SERVERS["eu"] + "/passport/login" and k0["json"]["email"] == "me@example.com" and "hunter2" not in str(k0)
        assert "x-auth-token" not in k0["headers"] and k0["headers"]["timezone"] == "GMT-01:30" and k0["json"]["time_zone"] == -5400000
        assert u2.endswith(happ.EMS_MODE) and k2["json"] == {"identifier_id": "s1", "scenario_type": 2, "region_type": 2}
        assert u3.endswith(happ.X1_COMMAND) and k3["json"] == {"station_id": "s2", "accuracy": 5}
        assert k3["headers"]["x-auth-token"] == "t1" and k3["headers"]["gtoken"] == hashlib.md5(b"u1").hexdigest()
        # the token kept is used again, with no login; a site with no schedule to give does not stop the others
        s2 = Session(ok(SITES), Resp(400, None), ok(X1))
        again = await A.AnkerCloud(s2, "me@example.com", "hunter2", server="com", auth=kept[0]).sites()
        assert again[0].plan is None and again[1].plan.custom and s2.asked[0][0].startswith(happ.SERVERS["com"])
        # refused (another login took its place): one new login, then asked again
        s3 = Session(Resp(401, None), login_ok("t2"), ok(SITES), ok(E5000), ok(X1))
        c3 = A.AnkerCloud(s3, "me@example.com", "hunter2", auth=kept[0])
        await c3.sites()
        assert c3.auth["token"] == "t2" and len(s3.asked) == 5
        # nearly expired: a new one first. Refused straight after a login: not logged in again and again
        s4 = Session(login_ok("t3", token_expires_at="soon"), Resp(200, {"code": 26084}))
        with pytest.raises(happ.AnkerError, match="refused the request"):
            await A.AnkerCloud(s4, "m", "p", auth={"token": "old", "expires": time.time() + 60}).sites()
        assert len(s4.asked) == 2
        # a save answered with "success" and no data
        c5 = A.AnkerCloud(Session(Resp(200, {"code": 0}), Resp(200, {"code": 0})), "m", "p", auth=kept[0])
        assert await c5.ask("x", {}, True) == {}
        with pytest.raises(happ.AnkerNoPlan, match="gave no data"):
            await c5.ask("x", {})
    asyncio.run(go())


@pytest.mark.parametrize("answer, kind, words", [
    (Resp(200, {"code": 26108}), happ.AnkerAuthError, "refused the email address or password"),
    (Resp(200, {"code": 26052}), happ.AnkerAuthError, "verification code"),
    (Resp(200, {"code": "100053"}), happ.AnkerAuthError, "24 hours"),
    (Resp(403, None), happ.AnkerAuthError, "did not accept"),
    (Resp(400, ValueError("not json")), happ.AnkerAuthError, "did not accept the login .*400"),
    (ok({"auth_token": ""}), happ.AnkerAuthError, "Anker app"),
    (Resp(200, {"code": 0, "data": None}), happ.AnkerAuthError, "gave no data"),
    (Resp(200, ValueError("a web page")), happ.AnkerError, "was not Anker's cloud"),      # (not a login refused: tried again)
    (Resp(200, {"code": float("inf"), "data": None}), happ.AnkerAuthError, "gave no data"),
    (Resp(429, {}), happ.AnkerError, "slow down"),
    (Resp(502, None), happ.AnkerError, r"not working just now \(502\)"),
    (Resp(200, {"code": 21105}), happ.AnkerError, "21105"),
    (asyncio.TimeoutError(), happ.AnkerError, "no answer"),
    (aiohttp.ClientConnectionError("me@example.com"), happ.AnkerError, r"could not reach Anker's cloud \(ClientConnectionError\)$"),
])
def test_login_failures(answer, kind, words):
    async def go():
        with pytest.raises(kind, match=words) as got:
            await A.AnkerCloud(Session(answer), "me@example.com", "p").sites()
        assert type(got.value) is kind
    asyncio.run(go())
