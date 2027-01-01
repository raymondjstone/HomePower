"""Optional advice (core/advice.py): losses, standard-rate import, nights, sizing, storm numbers, frost and appliance runs."""
from datetime import date, datetime, timedelta, timezone

import pytest

from core.advice import (FrostLog, HouseNights, LossLog, PeakImport, RunLog, delay_value, efficient_first_weights, frost_floor_pct, frost_left,
                         import_cause, max_gust, night_low, night_of, peak_text, sized_target, storm_from_number, yearly_cost)
from core.settings import SettingsError, build, clean

UTC = timezone.utc


def at(day, h, m=0):
    return datetime(2026, 12, day, h, m, tzinfo=UTC)


# ---------------------------------------------------------------- losses


def test_losses_day_and_view():
    log = LossLog()
    log.add("2026-12-01", "a", 0.0, 0.0, 0.0, 5.0, 2000, 0.10)          # first reading: the start of the day's level
    log.add("2026-12-01", "a", 60.0, 2.0, 0.0, 7.0, 2000, 0.10)         # 2 kWh in at 10p
    log.add("2026-12-01", "a", 120.0, 0.0, 1.5, 5.4, -1500, None)       # 1.5 kWh out
    for i in range(3):                                                    # idle, drifting down 0.1 a step
        log.add("2026-12-01", "a", 180.0 + 60 * i, 0.0, 0.0, 5.3 - 0.1 * i, 3, None)
    log.add("2026-12-01", "a", 400.0, 0.0, 0.0, 5.0, 3, None)           # a long gap: not drain
    log.add("2026-12-01", "a", 430.0, 0.0, 0.0, 5.2, 3, None)           # rising while idle: taken off again (#849)
    log.add("2026-12-01", "b", 0.0, 1.0, 0.0, None, None, 0.2)          # level never known: no loss
    log.add("2026-12-02", "a", 500.0, 0.0, 0.0, 5.0, 0, None)
    v = log.view("a", "2026-12-02")
    d = v["days"][0]
    assert d["in_kwh"] == 2.0 and d["out_kwh"] == 1.5 and d["loss_kwh"] == pytest.approx(0.3) and d["cost"] == pytest.approx(0.03)
    assert d["idle_h"] == pytest.approx(round(250 / 3600, 2))           # idle from 180 s to 430 s
    assert d["idle_kwh"] == pytest.approx(0.1) and v["share"] == pytest.approx(15.0) and v["cost_day"] == pytest.approx(0.03)
    vb = log.view("b", "2026-12-02")
    assert vb["loss_kwh_day"] is None and vb["cost_day"] is None and vb["share"] is None and vb["days"][0]["cost"] is None
    assert log.view("c", "2026-12-02") is None and log.view("a", "2026-12-01") is None     # today is not over
    drain = LossLog()                                                     # 0.6 kWh in, 1 kWh lost: mostly standby drain (#399)
    drain.add("2026-12-01", "a", 0.0, 0.0, 0.0, 5.0, 0, 0.1)
    drain.add("2026-12-01", "a", 60.0, 0.6, 0.0, 4.6, 600, 0.1)
    drain.add("2026-12-02", "a", 120.0, 0.0, 0.0, 4.6, 0, None)
    dv = drain.view("a", "2026-12-02")
    assert dv["loss_kwh_day"] == pytest.approx(1.0) and dv["share"] is None
    gap = LossLog()                                                       # not read for an hour (#269)
    gap.add("2026-12-01", "a", 0.0, 0.0, 0.0, 8.0, 0, None)
    gap.add("2026-12-01", "a", 3600.0, 0.0, 0.0, 6.0, 0, None)            # it fell 2 kWh unseen: not a loss
    gap.add("2026-12-01", "a", 3660.0, 0.0, 0.5, 5.4, -500, None)        # 0.5 out, 0.6 less held: 0.1 lost
    assert gap.view("a", "2026-12-02")["days"][0]["loss_kwh"] == pytest.approx(0.1) and gap.view("a", "2026-12-02")["days"][0]["idle_kwh"] == 0
    restarted = LossLog(gap.dump())                                       # Home Assistant restarted meanwhile (#273)
    restarted.add("2026-12-01", "a", 99999.0, 0.0, 0.0, 4.0, 0, None)    # 1.4 kWh lower, unseen: not a loss
    assert restarted.view("a", "2026-12-02")["days"][0]["loss_kwh"] == pytest.approx(0.1)
    again = LossLog(log.dump())
    assert again.view("a", "2026-12-02") == v
    log.forget("a")
    assert log.view("a", "2026-12-02") is None


def test_losses_damaged_and_trimmed():
    log = LossLog({"2026-12-01": {"a": {"in": "x", "s0": None, "s1": "nan"}, "b": 5}, "junk": {}, "2026-12-02": 3})
    assert log.days["2026-12-01"]["a"]["in"] == 0.0 and log.days["2026-12-01"]["a"]["s1"] is None and "b" not in log.days["2026-12-01"]
    assert LossLog(None).days == {} and LossLog([]).days == {}
    for i in range(30):
        log.add((date(2026, 1, 1) + timedelta(days=i)).isoformat(), "a", float(i), 1.0, 0.5, 3.0, 100, 0.1)
    assert len(log.days) == LossLog.KEEP_DAYS


def test_efficient_first():
    w = efficient_first_weights({"a": 0.98, "b": 0.66, "c": None})
    assert w["a"] == 1.0 and 0.2 < w["b"] < 0.21 and w["c"] == pytest.approx(round((0.82 / 0.98) ** 4, 3))
    assert efficient_first_weights({"a": 0.9, "b": None}) == {"a": 1.0, "b": 1.0}
    assert efficient_first_weights({"a": 1.0, "b": 0.1})["b"] == 0.05             # never left out entirely


# ---------------------------------------------------------------- standard-rate import


def test_import_cause():
    assert import_cause(None, 10, 0, 1000) is None
    assert import_cause(11, 10, 0, 1000) == "reserve"
    assert import_cause(50, 10, -950, 1000) == "limit"
    assert import_cause(50, 10, -400, 1000) == "fixed_output"
    assert import_cause(50, 10, 0, 1000, told=True) == "told" and import_cause(11, 10, 0, 1000, told=True) == "reserve"      # (#1233)
    assert import_cause(50, 10, 0, 0) == "not_discharging" and import_cause(50, 10, None, 1000) == "not_discharging"


def test_a_battery_that_follows_the_house_is_not_called_a_fixed_output():
    """#874: an X1 that went from 580 W to 2.5 kW with the kettle was "giving a fixed output below the house's use"."""
    assert import_cause(90, 10, -2500, 6000, -580) == "following" and import_cause(90, 10, -580, 6000, -575) == "fixed_output"
    assert import_cause(90, 10, -340, 6000, None) == "fixed_output" and import_cause(90, 10, -340, 6000, 0.0) == "fixed_output", "just started"
    main = lambda per: PeakImport.main_cause({"causes": {"a": per}}, "a")  # noqa: E731
    assert main({"following": 5, "fixed_output": 95}) == "following"
    assert main({"following": 2, "fixed_output": 8}) == "fixed_output" and main({"following": 3, "fixed_output": 200}) == "fixed_output"
    assert main({"following": 5, "fixed_output": 10, "limit": 40}) == "limit" and main({"not_discharging": 3}) == "not_discharging"
    p = PeakImport()
    for was, now_w in ((-500, -600), (-600, -500), (-500, -650), (-650, -640)):
        p.add(at(1, 21), 0.2, 0.3, False, 20, {"a": import_cause(90, 10, now_w, 6000, was)})
    v = p.view()[0]
    assert v["causes"] == {"a": "following"} and "Garage following the house's use, a few seconds behind" in peak_text(v, {"a": "Garage"}, "£")


def test_peak_import():
    p = PeakImport()
    p.add(at(1, 21), 0.5, 0.3, True, 20, {})                 # cheap: not counted
    p.add(at(1, 21), 0.5, 0.3, None, 20, {})                 # unknown rate: not counted
    p.add(at(1, 21), 0.5, 0.3, False, 0.5, {})               # nearly empty: not counted
    p.add(at(1, 21), 0.0, 0.3, False, 20, {})                # nothing imported
    assert p.days == {}
    p.add(at(1, 22), 0.3, 0.289, False, 25, {"a": "not_discharging", "b": "reserve", "c": None})
    p.add(at(1, 23), 0.5, None, False, 24, {"a": "not_discharging", "b": "limit"})
    p.add(at(1, 23), 0.1, 0.25, False, 24, {"b": "limit"})
    v = p.view()[0]
    assert v["kwh"] == 0.9 and v["cost"] == pytest.approx(0.112, abs=1e-3) and v["from"] == "22:00" and v["stored_kwh"] == 25
    assert v["price"] == 0.289 and v["causes"] == {"a": "not_discharging", "b": "limit"}
    assert PeakImport.main_cause(p.days["2026-12-01"], "zz") is None
    text = peak_text(v, {"a": "Garage"}, "£")
    assert text.startswith("Imported 0.9 kWh at up to £0.289 from 22:00 with 25.0 kWh stored: Garage not discharging") and "b already giving" in text
    assert peak_text({**v, "causes": {}}, {}, "£").endswith("stored.")
    again = PeakImport({**p.dump(), "x": 1, "2026-12-02": {"causes": "bad"}, "2026-12-03": {"causes": {"a": {"reserve": 2, "bogus": 1}, "b": 3}}})
    assert again.view(7)[0] == v and again.days["2026-12-02"]["causes"] == {} and again.days["2026-12-03"]["causes"] == {"a": {"reserve": 2}}
    p.forget("b")                                                         # a removed battery (#267)
    assert "b" not in p.view()[0]["causes"]
    for i in range(20):
        p.add(at(1, 22) + timedelta(days=i), 0.2, 0.3, False, 5, {})
    assert len(p.days) == PeakImport.KEEP_DAYS


# ---------------------------------------------------------------- nights, levels, sizing


def fill_night(n, day, house, socks, samples=70):
    t = datetime(2026, 11, 1, 1, 0, tzinfo=UTC) + timedelta(days=day)
    for i in range(samples):
        n.add(t + timedelta(minutes=2 * i), 60 + i % 30, house, socks)


def test_nights_base_load_and_risen():
    n = HouseNights()
    n.add(datetime(2026, 11, 1, 12, tzinfo=UTC), 90, 900, {"s": 50})            # daytime: only the level counts
    n.add(datetime(2026, 11, 1, 2, tzinfo=UTC), None, None, {})                 # nothing known
    n.add(datetime(2026, 11, 1, 2, tzinfo=UTC), None, -5, {})                   # an odd reading
    assert n.night("2026-11-01") is None and n.night("2026-10-01") is None
    for d in range(14):
        fill_night(n, d, 400, {"s": 100, "t": None, "u": -1})
    for d in range(14, 17):
        fill_night(n, d, 600, {"s": 100, "few": 20}, )
    n.add(datetime(2026, 11, 17, 1, tzinfo=UTC), 50, 600, {"few": 20})
    last = "2026-11-17"
    b = n.base_load(last, 6, ["s", "few", "missing"])
    assert b["house_w"] == 400 and b["sockets"]["s"] == 100 and "missing" not in b["sockets"] and b["unmetered_w"] >= 200
    assert n.base_load("2026-11-01", 3, ["s"]) is None                         # the first night not over yet
    assert n.base_load("2026-11-17", 3, ["s"])["nights"] == 7
    assert n.risen(last, 6) == (600, 400)
    assert HouseNights().risen(last, 6) is None
    flat = HouseNights()
    for d in range(17):
        fill_night(flat, d, 400, {})
    assert flat.risen(last, 6) is None
    part = HouseNights()                                                      # tonight, still being measured, is left out (#276)
    for d in range(17):
        fill_night(part, d, 600 if d >= 15 else 400, {})
    fill_night(part, 17, 600, {})                                             # 2026-11-18, 01:00-03:18 so far
    assert part.risen("2026-11-18", 6) == (600, 400)                          # once over, it counts
    assert part.risen("2026-11-18", 3) is None and part.base_load("2026-11-18", 3, [])["nights"] == 7
    again = HouseNights({**n.dump(), "bad": 1, "2026-01-01": {"soc": [1], "house": "x", "sockets": {"q": [1, 2], "r": 5}}})
    assert again.risen(last, 6) == (600, 400) and again.days["2026-01-01"]["sockets"] == {"q": [1.0, 2]}


def test_levels_and_sized():
    n = HouseNights()
    assert n.levels("2026-11-05") is None
    for d in range(1, 5):
        t = datetime(2026, 11, d, 6, tzinfo=UTC)
        n.add(t, 96, None, {})
        n.add(t + timedelta(hours=10), 57, None, {})
    assert n.levels("2026-11-05") == {"days": 4, "top_pct": 96, "low_pct": 57}
    for _ in range(40):
        n.add(datetime(2026, 12, 1, 6, tzinfo=UTC) + timedelta(days=_), 50, None, {})
    assert len(n.days) == HouseNights.KEEP_DAYS
    assert sized_target(None, 5, 0.5, 20, 10, 15) is None and sized_target(10, 0, 0.5, 0, 10, 15) is None
    assert sized_target(10, None, 0.5, 20, 10, 15) == 68                     # 10 + 11.5/20
    assert sized_target(10, 8, 0.5, 20, 10, 15) == 48
    assert sized_target(10, None, 0.5, 20, 10, 15, 0.8) == 82, "a fifth of what is stored is lost on the way out (#877)"
    assert sized_target(1, 50, 0.5, 20, 10, 15) == 10 and sized_target(100, 0, 0.5, 20, 10, 15) == 100
    assert yearly_cost(100, None) is None and yearly_cost(100, 0.25) == 219.0


# ---------------------------------------------------------------- storm from a number


def test_storm_and_gusts():
    assert not storm_from_number(None, 10, None) and storm_from_number(5, 10, None) and not storm_from_number(15, 10, None)
    assert storm_from_number(80, None, 60) and not storm_from_number(50, None, 60) and not storm_from_number(5, None, None)
    now = at(5, 12)
    fc = [{"datetime": (now + timedelta(hours=h)).isoformat(), "wind_gust_speed": g, "wind_speed": 10} for h, g in ((1, 40), (3, 70), (20, 99))]
    fc += [{"datetime": (now + timedelta(hours=2)).isoformat(), "wind_speed": 75}, {"datetime": "bad"}, "junk",
           {"datetime": (now + timedelta(hours=2)).isoformat(), "wind_speed": "x"}]
    assert max_gust(fc, now) == 75 and max_gust([], now) is None and max_gust("x", now) is None


# ---------------------------------------------------------------- frost


def test_frost():
    assert night_of(at(1, 20)) == "2026-12-01" and night_of(at(2, 3)) == "2026-12-01" and night_of(at(2, 12)) is None
    fc = [{"datetime": at(1, 19).isoformat(), "temperature": 1}, {"datetime": at(2, 4).isoformat(), "temperature": -3},
          {"datetime": at(2, 12).isoformat(), "temperature": -9}, {"datetime": "x"}, 5,
          {"datetime": at(2, 0).isoformat(), "templow": -5, "temperature": 2}]
    assert night_low(fc, date(2026, 12, 1), UTC) == -3
    assert night_low([fc[-1]], date(2026, 12, 1), UTC) == -5 and night_low(None, date(2026, 12, 1), UTC) is None
    log = FrostLog()
    log.add(at(1, 12), 1.0, -2)                        # daytime: not a night
    assert log.nights == {}
    log.add(at(1, 20), 0.5, None)
    log.add(at(2, 3), 1.5, -3)
    log.add(at(2, 4), -1.0, -1)
    log.add(at(3, 20), 0.01, -4)                       # cold, but the heater barely ran
    log.add(at(4, 20), 2.0, 5)                         # mild
    assert log.reserve_kwh(-2, "2026-12-09") == (2.0, 1) and log.reserve_kwh(-2, "2026-12-01") == (None, 0)
    again = FrostLog({**log.dump(), "bad": 1})
    assert again.reserve_kwh(-2, "2026-12-09") == (2.0, 1)
    for i in range(130):
        log.add(datetime(2027, 1, 1, 20, tzinfo=UTC) + timedelta(days=i), 1, 0)
    assert len(log.nights) == FrostLog.KEEP_NIGHTS
    assert frost_floor_pct(2, 20, 10) == 20 and frost_floor_pct(0, 20, 10) == 0 and frost_floor_pct(5, 0, 10) == 0
    assert [frost_left(4, x) for x in (0, .5, 1, 1.5, 2, 3.5, 4, 6)] == [4, 4, 3, 3, 2, 1, 0, 0] and frost_left(0, 1) == 0     # (#1335)
    assert frost_floor_pct(50, 20, 10) == 100 and frost_floor_pct(2, 20, 10, 0.8) == 23     # 10 + 2 / 0.8 of 20 kWh (#877)


# ---------------------------------------------------------------- appliance runs


def test_runs_energy():
    log = RunLog()
    t0 = at(1, 10)

    def e(mins, kwh, price=0.2):
        log.energy("sensor.w", t0 + timedelta(minutes=mins), 1000.0 + 60 * mins, kwh, price)
    e(0, 0.4)                                   # first reading: where the counter is
    e(1, None)
    e(2, 0.4)
    assert log.view("sensor.w") == {"runs": [], "now": None}
    e(3, 0.1)                                   # it started again: a new programme
    e(30, 0.6, None)
    assert log.view("sensor.w")["now"]["kwh"] == 0.6 and log.view("sensor.w")["now"]["cost"] is None
    e(60, 1.0)
    e(200, 1.0)                                 # no rise for over 2 hours: the run is over
    v = log.view("sensor.w")
    assert v["now"] is None and v["runs"][0]["kwh"] == 1.0 and v["runs"][0]["cost"] is None
    e(210, 0.2)                                 # the next programme
    e(240, 0.9)
    e(250, 0.0)                                 # and the one after starts: the last is closed at once
    v = log.view("sensor.w")
    assert v["runs"][0]["end"] == "2026-12-01T14:00+00:00"           # when it last rose, not when the next began (#275)
    assert len(v["runs"]) == 2 and v["runs"][0]["kwh"] == pytest.approx(0.9) and v["runs"][0]["cost"] == pytest.approx(0.18)
    assert v["runs"][1]["end"] == "2026-12-01T11:00+00:00"           # when it last rose
    e(260, 0.001)                               # a tiny run is not kept
    e(500, 0.001)
    assert len(log.view("sensor.w")["runs"]) == 2
    again = RunLog({"runs": {"sensor.w": log.dump()["runs"]["sensor.w"] + ["junk"], "sensor.x": "bad"}})
    assert len(again.runs["sensor.w"]) == 2 and "sensor.x" not in again.runs
    assert RunLog(None).runs == {} and RunLog({"runs": []}).runs == {}
    assert not log.move("sensor.other", "sensor.new") and "sensor.new" not in log.runs      # a sensor renamed that has no runs
    assert log.move("sensor.w", "sensor.new") and "sensor.w" not in log.runs and len(log.runs["sensor.new"]) == 2
    log.keep_only(set())
    assert log.runs == {} and log._live == {}


def test_small_rises_of_an_energy_sensor_add_up():
    """One that counts in tenths of a watt-hour rises by less than is counted at each reading: a fifth of a wash was lost (#1315)."""
    log, t = RunLog(), datetime(2026, 12, 3, 10, 0)
    for i in range(1001):                                     # 0.3 Wh every 10 s: about 108 W, 0.3 kWh in all
        log.energy("sensor.w", t + timedelta(seconds=10 * i), 10.0 * i, 0.0003 * i, 0.2)
    now = log.view("sensor.w")["now"]
    assert abs(now["kwh"] - 0.3) < 0.001 and abs(now["cost"] - 0.06) < 0.001, now


def test_runs_power_and_keep():
    log = RunLog()
    t0 = at(1, 10)
    for i in range(10):
        log.power("sensor.p", t0 + timedelta(minutes=i), 100.0 + 60 * i, 200.0, 60, 0.3)
    log.power("sensor.p", t0 + timedelta(minutes=11), 760.0, None, 60, 0.3)
    assert log.view("sensor.p")["now"]["kwh"] == pytest.approx(0.033, abs=1e-3)
    log.power("sensor.p", t0 + timedelta(minutes=30), 2000.0, 5.0, 60, 0.3)       # off for over 10 minutes: the print is over
    run = log.view("sensor.p")["runs"][0]
    assert run["kwh"] == pytest.approx(0.033, abs=1e-3) and run["cost"] == pytest.approx(0.01, abs=1e-3)
    log.power("sensor.p", t0, 3000.0, 1.0, 60, 0.3)                                # off, nothing running
    for k in range(12):
        for i in range(3):
            log.power("sensor.q", t0, 5000.0 + 1000 * k + 60 * i, 3000.0, 60, None)
        log.power("sensor.q", t0, 5000.0 + 1000 * k + 800, 0.0, 60, None)
    assert len(log.runs["sensor.q"]) == 10 and log.runs["sensor.q"][0]["cost"] is None


def test_a_run_goes_on_over_a_restart():
    """(#809) Restarted at every reading, the runs come out as without; one from long before is closed, not joined."""
    import json
    t0 = at(1, 10)
    plain, saved = RunLog(), RunLog()
    for i in range(60):
        for log in (plain, saved):
            log.power("sensor.p", t0 + timedelta(minutes=i), 1000.0 + 60 * i, 200.0 if i < 20 else 0.0, 60, 0.3)
            log.energy("sensor.w", t0 + timedelta(minutes=i), 1000.0 + 60 * i, 0.9 if i < 2 else i / 100, 0.2)
        saved = RunLog(json.loads(json.dumps(saved.dump())))
        assert saved.dump() == plain.dump(), i
    assert len(plain.runs["sensor.p"]) == 1 and plain.view("sensor.w")["now"]["kwh"] == pytest.approx(0.59)
    log = RunLog({"live": {"sensor.p": {"kwh": 1.0, "cost": 0.3, "priced": True, "start": "x", "last_t": 1000.0, "last_v": None}}})
    log.power("sensor.p", t0, 20000.0, 200.0, 60, 0.3)
    v = log.view("sensor.p")
    assert v["runs"][0]["kwh"] == 1.0 and v["now"]["kwh"] < 0.01
    assert RunLog({"live": []})._live == {} and RunLog({"live": {"a": 5, "b": {}, "c": {"last_t": "nan"}}})._live == {}


def test_delay_value():
    now = at(1, 20)
    assert delay_value(now + timedelta(hours=3, minutes=40), now, "h", 0, 24, 1) == (3, "")
    assert delay_value(now + timedelta(hours=3, minutes=40), now, "min", 0, 1440, 30) == (210, "")
    assert delay_value(now + timedelta(hours=30), now, "hours", 0, 24, 0.5) == (24, "long")        # cut to its longest (#266)
    assert delay_value(now - timedelta(hours=1), now, None, 1, 24, 0) == (1, "short")             # raised to its shortest (#274)
    assert delay_value(now + timedelta(minutes=5), now, "s", 0, 86400, 1) == (300, "")            # in seconds, not minutes (#266)
    from zoneinfo import ZoneInfo
    home = ZoneInfo("Europe/London")            # both on the home's clock, the clocks changing between them (#860)
    assert delay_value(datetime(2026, 3, 29, 5, tzinfo=home), datetime(2026, 3, 28, 23, tzinfo=home), "h", 0, 24, 1) == (5, "")
    assert delay_value(datetime(2026, 10, 25, 5, tzinfo=home), datetime(2026, 10, 24, 23, tzinfo=home), "h", 0, 24, 1) == (7, "")


# ---------------------------------------------------------------- the settings behind them


def test_settings():
    assert build({}).losses_report is False and build({}).sized_margin_pct == 15 and build({}).engine.auto_margin == pytest.approx(1.15)
    c = clean({"appliance_energy_entities": "sensor.a; sensor.b, sensor.a\nsensor.c", "frost_below_c": "-2", "storm_below": "",
               "sized_margin_pct": "20", "storm_number_entity": "weather.home", "frost_entity": "switch.heater"})
    assert c["appliance_energy_entities"] == "sensor.a, sensor.b, sensor.c" and c["frost_below_c"] == -2.0 and c["storm_below"] is None
    assert build(c).appliance_energy_entities == ["sensor.a", "sensor.b", "sensor.c"] and build(c).engine.auto_margin == pytest.approx(1.2)
    assert build({"appliance_energy_entities": "sensor.a, switch.b, sensor."}).appliance_energy_entities == ["sensor.a"]
    assert clean({"sized_margin_pct": ""})["sized_margin_pct"] == 15 and clean({"sized_margin_pct": None})["sized_margin_pct"] == 15   # (#270)
    for bad in ({"appliance_energy_entities": "switch.x"}, {"sized_margin_pct": 101}, {"frost_load_w": 30000}, {"frost_below_c": 20},
                {"storm_number_entity": "switch.x"}, {"frost_entity": "light.x"}):
        with pytest.raises(SettingsError):
            clean(bad)


# ---------------------------------------------------------------- planned power cuts (#293)


def test_calendar_spans_and_outage_window():
    from core.advice import calendar_spans, outage_window
    reply = {"calendar.cuts": {"events": [
        {"start": "2026-12-08T09:00:00+00:00", "end": "2026-12-08T13:00:00+00:00", "summary": "UKPN planned work"},
        {"start": "2026-12-10", "end": "2026-12-11", "summary": "all day"},
        {"start": "junk", "end": "2026-12-11"}, {"start": "2026-12-12T10:00:00+00:00", "end": "2026-12-12T09:00:00+00:00"},
        {"start": "2026-12-12T10:00:00+00:00", "end": "2026-12-13"}, "x"]}}
    spans = calendar_spans(reply, "calendar.cuts")
    assert [s[2] for s in spans] == ["UKPN planned work", "all day"]
    assert calendar_spans(None, "calendar.cuts") == [] and calendar_spans({"calendar.cuts": {"events": "x"}}, "calendar.cuts") == []
    assert outage_window(spans, at(8, 2), 6) == {"start": "2026-12-08T09:00:00+00:00", "end": "2026-12-08T13:00:00+00:00",
                                                 "summary": "UKPN planned work", "active": False, "under_way": False}
    assert outage_window(spans, at(8, 3), 6)["active"] and not outage_window(spans, at(8, 3), 6)["under_way"]
    assert outage_window(spans, at(8, 10), 6)["under_way"]
    nxt = outage_window(spans, at(8, 14), 6)
    assert nxt["summary"] == "all day" and nxt["start"] == "2026-12-10T00:00:00+00:00" and not nxt["active"]
    assert outage_window(spans, at(11, 1), 6) is None


def test_a_level_that_only_moves_up_and_down_is_no_standby_loss():
    """#849: only the falls were added up."""
    log = LossLog()
    for i in range(2000):
        log.add("2026-12-01", "a", i * 10.0, 0, 0, 5.0 + 0.005 * (i % 2) - i * 0.0001, 0.0, None)      # 0.2 kWh lost in all
        log.add("2026-12-01", "b", i * 10.0, 0, 0, 5.0 + i * 0.0001, 0.0, None)                        # rising: no loss
    assert [log.view(x, "2026-12-02")["days"][0]["idle_kwh"] for x in ("a", "b")] == [pytest.approx(0.2, abs=0.02), 0.0]


def test_the_hours_before_a_planned_cut_are_real_ones_over_a_clock_change():
    """#857: an all-day cut on 30 March, 24 hours of notice: the clocks go forward on the 29th."""
    from zoneinfo import ZoneInfo

    from core.advice import calendar_spans, outage_window
    london = ZoneInfo("Europe/London")
    spans = calendar_spans({"c": {"events": [{"start": "2026-03-30", "end": "2026-03-31", "summary": "x"}]}}, "c")
    active = [outage_window(spans, datetime(2026, 3, 28, h, m, tzinfo=london), 24)["active"] for h, m in ((22, 59), (23, 1))]
    assert active == [False, True]


def test_a_few_watt_hours_at_the_standard_rate_are_not_a_day_to_explain():
    # #1129: "0 kWh" today, with every battery judged by one reading
    p = PeakImport()
    now = datetime(2026, 12, 29, 7, 34)
    p.add(now, 0.004, 0.2886, False, 35.3, {"a": "fixed_output"})
    assert p.view() == [] and p.days["2026-12-29"]["kwh"] == 0.004
    p.add(now, 0.046, 0.2886, False, 35.3, {"a": "fixed_output"})
    assert [(r["day"], r["kwh"]) for r in p.view()] == [("2026-12-29", 0.05)]


def test_a_run_under_way_is_carried_on_after_a_restart_when_the_clock_was_put_right_meanwhile():
    from core.advice import RunLog
    log, now = RunLog(), datetime(2026, 11, 3, 10, 0, tzinfo=timezone.utc)
    log.power("sensor.p", now, 1000.0, 500.0, 0.0, 0.3)
    log.power("sensor.p", now, 1060.0, 500.0, 60.0, 0.3)
    again = RunLog(log.dump(86400.0))                              # the clock was a day behind at the start
    again.power("sensor.p", now, 86400.0 + 1180.0, 500.0, 60.0, 0.3)
    assert again.runs == {} and round(again.view("sensor.p")["now"]["kwh"], 4) == round(2 * 500 * 60 / 3.6e6, 3)
