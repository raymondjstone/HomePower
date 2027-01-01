"""The extras of #410-#420, HA-free: the bill check, live Octopus prices, the evening preview, heating as storage, the
good-time sensors, dirty panels, charge readings that jump or stick, alarm help, who gets which messages, the year in review
and the setup copy."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from core import billcheck, evening, gauge, goodtime, heatstore, octopus_live, routes, setup_copy, soiling, yearly
from core.alarm_help import FAULT, HELP, explain, with_help
from core.anker_x1_map import X1_ALARMS
from core.plan_calendar import CHEAP, EVENT, PlanEvent
from core.settings import SettingsError, build, clean
from core.tariff_guess import KNOWN, comparison_lines
from core.tariffs import parse_tariffs

LON = ZoneInfo("Europe/London")


# ---------------------------------------------------------------- bill check (#410)


def test_units():
    assert billcheck.kwh_from("1500", "Wh") == 1.5 and billcheck.kwh_from("2", None) == 2.0 and billcheck.kwh_from("0.5", "MWh") == 500
    assert billcheck.kwh_from("x", "kWh") is None and billcheck.kwh_from("nan", "kWh") is None and billcheck.kwh_from("-1", "kWh") is None
    assert billcheck.kwh_from("3", "W") is None
    assert billcheck.money_from("250", "p") == 2.5 and billcheck.money_from("2.5", "GBP") == 2.5
    assert billcheck.money_from("250", "ct") == 2.5 and billcheck.money_from("250", "öre") == 2.5 and billcheck.money_from("250", "¢") == 2.5   # (#446)
    assert billcheck.money_from(None, "GBP") is None and billcheck.money_from("inf", "") is None and billcheck.money_from("-2", "") is None


def test_bill_log_counts_rises_and_resets():
    b = billcheck.BillLog()
    b.add_supplier("2026-12-01", "kwh", 10.0)          # first reading: where counting starts
    assert "2026-12-01" not in b.days
    b.add_supplier("2026-12-01", "kwh", 12.0)
    b.add_supplier("2026-12-01", "kwh", None)          # no reading: nothing
    b.add_supplier("2026-12-01", "kwh", 500.0)         # a jump no house makes: left out (but taken as the new count)
    b.add_supplier("2026-12-02", "kwh", 0.5, 0)        # a daily total starting again: all of it counts
    b.add_supplier("2026-12-02", "cost", 1.0)
    b.add_supplier("2026-12-02", "cost", 1.6)
    b.add_supplier("2026-12-02", "kwh", 0.0)           # a sensor reading 0 for a moment on the same day: ignored ...
    b.add_supplier("2026-12-02", "kwh", 0.5)           # ... so its return is no rise (not the whole day again)
    assert b.days["2026-12-01"]["sup_kwh"] == 2.0 and b.days["2026-12-02"]["sup_kwh"] == 0.5
    late = billcheck.BillLog()
    late.add_supplier("2026-12-01", "kwh", 11.0, 23)
    late.add_supplier("2026-12-01", "kwh", 12.0, 23)
    late.add_supplier("2026-12-02", "kwh", 12.0, 0)    # yesterday's total still shown after midnight ...
    late.add_supplier("2026-12-02", "kwh", 0.1, 0)     # ... then starting again: the reset, though the day changed before
    late.add_supplier("2026-12-02", "kwh", 0.4, 1)
    late.add_supplier("2026-12-02", "kwh", 0.0, 2)     # a glitch later in the small hours (already reset today): ignored
    late.add_supplier("2026-12-02", "kwh", 0.6, 9)
    assert late.days["2026-12-02"]["sup_kwh"] == pytest.approx(0.6) and late.reset_day == {"kwh": "2026-12-02"}
    assert billcheck.BillLog(late.dump()).reset_day == late.reset_day
    assert b.days["2026-12-02"]["sup_cost"] == pytest.approx(0.6) and b.days["2026-12-01"]["sup_whole"] == 0.0 \
        and b.days["2026-12-02"]["sup_whole"] == 1.0          # (the first day began before the first reading: not whole, #436)
    b.add_own("2026-12-02", 0.4, 0.3, True)
    b.add_own("2026-12-02", 0.1, None, False)          # no price: counted, not costed
    assert b.days["2026-12-02"]["own_kwh"] == pytest.approx(0.5) and b.days["2026-12-02"]["own_cost"] == pytest.approx(0.12)
    assert b.days["2026-12-02"]["own_whole"] == 1.0
    again = billcheck.BillLog(b.dump())                # kept over a restart, the last readings too
    assert again.days == b.days and again.last == b.last and again.last_day == {"kwh": "2026-12-02", "cost": "2026-12-02"}
    assert billcheck.BillLog({"last": {"kwh": 1}, "last_day": {"kwh": "junk", "cost": "2026-12-02"}}).last_day == {}
    assert billcheck.BillLog({"days": {"junk": {}, "2026-12-03": "x"}, "last": {"kwh": None, "other": 1}}).days == {}
    assert billcheck.BillLog("junk").days == {} and billcheck.BillLog({"days": []}).last == {}
    rows = b.rows("2026-12-03")
    assert [r["day"] for r in rows] == ["2026-12-02"] and rows[0]["whole"] and rows[0]["sup_cost"] == 0.6
    assert b.rows("2026-12-02") == []                  # today is never a whole day yet
    for i in range(70):
        b.add_own(f"2027-01-{1 + i % 28:02d}" if i < 28 else f"2027-02-{1 + i % 28:02d}" if i < 56 else f"2027-03-{1 + i % 28:02d}", 1, 0.1, True)
    assert len(b.days) <= billcheck.KEEP_DAYS


@pytest.mark.parametrize("lifetime", [True, False])
def test_bill_log_leaves_out_days_whose_midnight_the_supplier_sensor_missed(lifetime):
    """A sensor offline over a night made a false alarm: its rise was put on the wrong day, or lost (#729)."""
    b, total = billcheck.BillLog(), 100.0
    for d in range(1, 13):
        day, today = f"2026-12-{d:02d}", 0.0
        for h in range(24):
            b.add_own(day, 0.5, 0.2, True)
            total, today = total + 0.5, today + 0.5
            off = (d == 5 and h >= 12) or d == 6 or (d == 7 and h < 9) or (d == 9 and h == 23)
            b.add_supplier(day, "kwh", None if off else total if lifetime else today, h)
            b.add_supplier(day, "cost", None if d == 11 and h > 20 else total if lifetime else today, h)
        b = billcheck.BillLog(b.dump())
    rows = b.rows("2026-12-13")
    assert [r["day"][-2:] for r in rows if r["whole"]] == ["02", "03", "04", "08"]
    assert all(r["own_kwh"] == r["sup_kwh"] for r in rows if r["whole"])


@pytest.mark.parametrize("back,whole", [(0, True), (2, True), (3, False), (6, False)])
def test_bill_log_does_not_take_a_day_first_read_in_the_morning_as_whole(back, whole):
    """#1342: silent from 23:50 until after the cheap charging, a daily total stood above yesterday's: most of the night was lost."""
    b = billcheck.BillLog()
    for h in range(24):
        b.add_supplier("2026-12-01", "kwh", 4.0 + h / 4, h)
    b.add_supplier("2026-12-02", "kwh", 12.0, back)
    b.add_supplier("2026-12-02", "kwh", 15.0, 23)
    b.add_supplier("2026-12-03", "kwh", 0.1, 0)
    b.days["2026-12-01"]["sup_whole"] = 1.0
    assert b.days["2026-12-02"]["sup_whole"] == float(whole) and b.days["2026-12-03"]["sup_whole"] == 1.0
    again = billcheck.BillLog()
    again.add_supplier("2026-12-01", "kwh", 1.0, 0)
    again.add_supplier("2026-12-01", "kwh", 9.0, 23)
    again.days["2026-12-01"]["sup_whole"] = 1.0
    again.add_supplier("2026-12-02", "kwh", 12.0, back)
    assert again.days["2026-12-01"]["sup_whole"] == 1.0          # (the day before was read to its end)


def _rows(n, own, sup, own_cost=None, sup_cost=None, whole=True):
    return [{"day": f"2026-12-{i + 1:02d}", "own_kwh": own, "sup_kwh": sup, "own_cost": own_cost or 0.0, "sup_cost": sup_cost, "whole": whole}
            for i in range(n)]


def test_drift():
    assert billcheck.drift(_rows(4, 10, 10), None) is None                     # too few whole days
    assert billcheck.drift(_rows(9, 10, 10, whole=False), None) is None
    d = billcheck.drift(_rows(9, 11, 10, 2.0, 2.5), 0.5)
    assert d["days"] == 7 and d["kwh_pct"] == 10.0 and d["own_cost"] == 17.5 and d["sup_cost"] == 17.5 and d["cost_pct"] == 0.0
    assert billcheck.drift(_rows(7, 1, 0.1), None)["kwh_pct"] is None              # next to no import: no percentage
    assert "cost_pct" not in billcheck.drift(_rows(7, 10, 10), None)                # no supplier cost
    assert billcheck.drift(_rows(7, 10, 10, 0.01, 0.01), None)["cost_pct"] is None
    assert billcheck.drift_text(d, 15, "£") is None
    t = billcheck.drift_text({**d, "kwh_pct": 20.0, "cost_pct": -30.0}, 15, "£")
    assert "grid sensor" in t and "+20%" in t and "-30%" in t and "£17.50" in t
    assert billcheck.drift_text({"kwh_pct": None, "days": 7}, 10, "£") is None
    t = billcheck.drift_text({**d, "kwh_pct": 0.0, "cost_pct": -150.0, "own_cost": -0.4}, 15, "£")      # a week at prices below zero
    assert "-£0.40" in t and "£-" not in t


# ---------------------------------------------------------------- live Octopus prices (#411)


NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def test_pick_products():
    body = {"results": [
        {"code": "GO-VAR-22-10-14", "display_name": "Octopus Go", "direction": "IMPORT", "available_from": "2022-10-14T00:00:00+01:00", "available_to": None},
        {"code": "GO-OLD", "display_name": "Octopus Go", "direction": "IMPORT", "available_from": "2020-01-01T00:00:00Z"},
        {"code": "GO-SOON", "display_name": "Octopus Go", "direction": "IMPORT", "available_from": "2027-01-01T00:00:00Z"},
        {"code": "GO-ENDED", "display_name": "Octopus Go", "direction": "IMPORT", "available_from": "2023-01-01T00:00:00Z", "available_to": "2024-01-01T00:00:00Z"},
        {"code": "FLUX-IMPORT-23-02-14", "display_name": "Octopus Flux Import", "direction": "IMPORT", "available_from": "2023-02-14T00:00:00Z"},
        {"code": "FLUX-EXPORT", "display_name": "Octopus Flux Import", "direction": "EXPORT", "available_from": "2023-02-14T00:00:00Z"},
        {"code": "PREPAY", "display_name": "Flexible Octopus", "direction": "IMPORT", "is_prepay": True, "available_from": "2023-02-14T00:00:00Z"},
        {"code": "VAR-22-11-01", "display_name": "Flexible Octopus", "direction": "IMPORT", "available_from": "2023-03-28T10:35:00"},
        {"code": "", "display_name": "Cosy Octopus", "direction": "IMPORT", "available_from": "2023-02-14T00:00:00Z"},
        {"code": "COSY-X", "display_name": "Cosy Octopus", "direction": "IMPORT", "available_from": "junk"},
        {"code": "AGILE", "display_name": "Agile Octopus", "direction": "IMPORT", "available_from": "2023-02-14T00:00:00Z"},
        {"code": "GO-FIX-26-12-01", "display_name": "Octopus Go", "direction": "IMPORT", "is_variable": False, "available_from": "2026-12-01T00:00:00Z"},
        "junk"]}
    got = octopus_live.pick_products(body, NOW)
    assert got == {"Octopus Go": "GO-VAR-22-10-14", "Octopus Flux": "FLUX-IMPORT-23-02-14", "Flexible Octopus": "VAR-22-11-01"}
    assert octopus_live.pick_products(None, NOW) == {} and octopus_live.pick_products({"results": "x"}, NOW) == {}


def test_day_and_night_rates():
    """#757: Intelligent Octopus Go has no standard rate since November 2026, only day and night ones."""
    start, end = octopus_live.day_span(datetime(2026, 12, 10, 15, tzinfo=LON))
    hours = (("23:30", "05:30"),)
    day = {"results": [_r(36.12, "2026-01-01T00:00:00Z", "2026-11-04T00:00:00Z"), _r(34.1553, "2026-11-04T00:00:00Z", None)]}
    night = {"results": [_r(9.9, "2026-11-04T00:00:00Z", None), _r(8.0, "2027-01-01T00:00:00Z", None), _r(1.0, "junk", None),
                         _r(7.0, "2026-10-01T00:00:00Z", "junk")]}
    got = octopus_live.two_rates(day, night, start, end, hours)
    assert got == {"peak": 0.3416, "cheap": 0.099, "windows": [("23:30", "05:30")]}
    assert octopus_live.lines({"Intelligent Octopus Go": got}) == ["Intelligent Octopus Go; peak=0.3416; cheap=0.099; window=23:30-05:30"]
    assert octopus_live.two_rates(day, None, start, end, hours) is None and octopus_live.two_rates(day, night, start, end, ()) is None


def test_urls():
    assert octopus_live.products_url().startswith("https://api.octopus.energy/v1/products/?brand=OCTOPUS_ENERGY")
    assert "is_variable=true" in octopus_live.products_url()
    u = octopus_live.rates_url("GO-VAR-22-10-14", "C", "standard-unit-rates", NOW, NOW + timedelta(days=1))
    assert u == ("https://api.octopus.energy/v1/products/GO-VAR-22-10-14/electricity-tariffs/E-1R-GO-VAR-22-10-14-C/standard-unit-rates/"
                 "?period_from=2026-12-10T12%3A00%3A00Z&period_to=2026-12-11T12%3A00%3A00Z")


def _r(v, a, b, pm=None):
    return {"value_inc_vat": v, "valid_from": a, "valid_to": b, "payment_method": pm}


def test_day_rates():
    start, end = octopus_live.day_span(datetime(2026, 12, 10, 15, tzinfo=LON))
    assert (start.hour, end.date().day, end.hour) == (0, 11, 0)
    go = {"results": [_r(34.53, "2026-12-10T05:30:00Z", "2026-12-11T00:30:00Z"), _r(9.4, "2026-12-10T00:30:00Z", "2026-12-10T05:30:00Z"),
                      _r(34.53, "2026-12-09T05:30:00Z", "2026-12-10T00:30:00Z")]}
    assert octopus_live.day_rates(go, start, end, LON) == {"peak": 0.3453, "cheap": 0.094, "windows": [("00:30", "05:30")]}
    cosy = {"results": [_r(14.12, "2026-12-10T22:00:00Z", "2026-12-11T00:00:00Z"), _r(28.8, "2026-12-10T19:00:00Z", "2026-12-10T22:00:00Z"),
                        _r(43.19, "2026-12-10T16:00:00Z", "2026-12-10T19:00:00Z"), _r(14.12, "2026-12-10T13:00:00Z", "2026-12-10T16:00:00Z"),
                        _r(28.8, "2026-12-10T07:00:00Z", "2026-12-10T13:00:00Z"), _r(14.12, "2026-12-10T04:00:00Z", "2026-12-10T07:00:00Z"),
                        _r(28.8, "2026-12-10T00:00:00Z", "2026-12-10T04:00:00Z")]}
    c = octopus_live.day_rates(cosy, start, end, LON)
    assert c["cheap"] == 0.1412 and c["windows"] == [("04:00", "07:00"), ("13:00", "16:00"), ("22:00", "00:00")]
    # three rates (#421): the dearest is the peak rate in its own hours, the standard rate the one between
    assert c["peak"] == 0.288 and c["dear"] == 0.4319 and c["dear_windows"] == [("16:00", "19:00")]
    flex = {"results": [_r(26.6, "2026-09-30T23:00:00Z", None, "DIRECT_DEBIT"), _r(28.1, "2026-09-30T23:00:00Z", None, "NON_DIRECT_DEBIT")]}
    assert octopus_live.day_rates(flex, start, end, LON) == {"peak": 0.266, "cheap": None, "windows": []}
    over = {"results": [_r(10.0, "2026-12-10T23:00:00Z", "2026-12-11T00:00:00Z"), _r(10.0, "2026-12-10T00:00:00Z", "2026-12-10T02:00:00Z"),
                        _r(30.0, "2026-12-10T02:00:00Z", "2026-12-10T23:00:00Z")]}
    assert octopus_live.day_rates(over, start, end, LON)["windows"] == [("23:00", "02:00")]      # one window over midnight
    back = {"results": [_r(10.0, "2026-12-10T01:00:00Z", "2026-12-10T02:00:00Z"), _r(10.0, "2026-12-10T00:00:00Z", "2026-12-10T01:00:00Z"),
                        _r(30.0, "2026-12-10T02:00:00Z", "2026-12-11T00:00:00Z")]}
    assert octopus_live.day_rates(back, start, end, LON)["windows"] == [("00:00", "02:00")]      # back to back: one window
    whole = {"results": [_r(10.0, "2026-12-09T00:00:00Z", "2026-12-12T00:00:00Z"), _r(20.0, "2026-12-11T00:00:00Z", "2026-12-12T00:00:00Z")]}
    assert octopus_live.day_rates(whole, start, end, LON) == {"peak": 0.1, "cheap": None, "windows": []}     # (the second is outside the day)
    assert octopus_live.day_rates({"results": [_r("x", "2026-12-10T00:00:00Z", None), _r(5, "junk", None), {"x": 1}, "junk"]}, start, end, LON) is None
    assert octopus_live.day_rates({"results": [_r(5000, "2026-12-10T00:00:00Z", None)]}, start, end, LON) is None
    assert octopus_live.day_rates(None, start, end, LON) is None
    cut = {"results": [_r(10.0, "2026-12-10T00:00:00Z", "2026-12-10T00:00:00Z"), _r(20.0, "2026-12-10T00:00:00Z", "2026-12-11T00:00:00Z")]}
    assert octopus_live.day_rates(cut, start, end, LON) == {"peak": 0.2, "cheap": None, "windows": []}
    tiny = {"results": [_r(10.0, "2026-12-10T05:00:00.000001Z", "2026-12-10T05:00:00.000002Z"), _r(20.0, "2026-12-10T00:00:00Z", "2026-12-11T00:00:00Z")]}
    assert octopus_live.day_rates(tiny, start, end, LON)["cheap"] is None                            # a window shorter than a minute


def test_standing_and_lines():
    assert octopus_live.standing({"results": [_r(41.0, "2026-01-01T00:00:00Z", None), _r(42.29, "2026-10-20T23:00:00Z", None)]}) == 0.4229
    assert octopus_live.standing({"results": []}) is None
    live = {"Octopus Go": {"peak": 0.3453, "cheap": 0.094, "windows": [("00:30", "05:30")], "standing": 0.4229},
            "Flexible Octopus": {"peak": 0.266, "cheap": None, "windows": [], "standing": None}, "Cosy Octopus": {"peak": None}}
    ls = octopus_live.lines(live)
    assert ls == ["Octopus Go; peak=0.3453; cheap=0.094; window=00:30-05:30; standing=0.4229", "Flexible Octopus; peak=0.266"]
    assert len(parse_tariffs("\n".join(ls))) == 2
    flux = octopus_live.lines({"Octopus Flux": {"peak": 0.29, "cheap": 0.17, "windows": [("02:00", "05:00")], "dear": 0.41,
                                                "dear_windows": [("16:00", "19:00")], "standing": None}})
    assert flux == ["Octopus Flux; peak=0.29; cheap=0.17; window=02:00-05:00; dear=0.41; dear_window=16:00-19:00"]
    assert parse_tariffs(flux[0])[0]["dear"] == 0.41
    assert octopus_live.lines(live, standing=False)[0] == "Octopus Go; peak=0.3453; cheap=0.094; window=00:30-05:30"
    text = comparison_lines(0.3, 0.1, [("23:30", "05:30")], live=live, current_standing=0.5)
    out = parse_tariffs(text)
    assert [t["name"] for t in out] == ["My tariff", *[k.name for k in KNOWN], "Flexible Octopus"]
    assert out[0]["standing"] == 0.5 and out[1]["peak"] == 0.3453 and out[1]["standing"] == 0.4229     # Octopus Go at today's prices
    assert "standing" not in comparison_lines(0.3, 0.1, [("23:30", "05:30")], live=live)     # (own unknown: none, to be fair)
    assert out[2]["peak"] == next(k.peak for k in KNOWN if k.name == "Intelligent Octopus Go")     # the rest at typical prices
    assert comparison_lines(None, live=None).splitlines()[0].startswith("Octopus Go")


# ---------------------------------------------------------------- the evening preview (#412)


def test_preview_text():
    now = datetime(2026, 12, 10, 20, tzinfo=LON)
    ev = [PlanEvent(now + timedelta(hours=3, minutes=30), now + timedelta(hours=9, minutes=30), CHEAP),
          PlanEvent(now + timedelta(hours=4), now + timedelta(hours=8), "X1: charge"),
          PlanEvent(now + timedelta(hours=21), now + timedelta(hours=22), EVENT),
          PlanEvent(now - timedelta(hours=3), now - timedelta(hours=2), "old: charge"),
          PlanEvent(now + timedelta(hours=30), now + timedelta(hours=31), "far: charge")]
    t = evening.preview_text(ev, now, now + timedelta(hours=24), soc=45.33, solar_kwh=9.24, cost=1.1, currency="£")
    assert "at 45% now" in t and "Cheap rate 23:30-Fri 05:30" in t and "X1: charge Fri 00:00-Fri 04:00" in t
    assert "Grid event Fri 17:00-Fri 18:00" in t and "about £1.10" in t and "about 9.2 kWh" in t and "old" not in t and "far" not in t
    # nothing sent: said (#1241)
    kw = dict(soc=None, solar_kwh=None, cost=None, currency="£")
    t = evening.preview_text(ev, now, now + timedelta(hours=24), idle="HomePower is paused", **kw)
    assert t.endswith("HomePower is paused: none of this is sent to the batteries.")
    assert "none of this" not in evening.preview_text(ev[:1], now, now + timedelta(hours=24), idle="HomePower is paused", **kw)
    assert "Grid event Fri 17:00-Fri 18:00." in evening.preview_text(ev, now, now + timedelta(hours=24), told=False, **kw)
    many = [PlanEvent(now + timedelta(minutes=10 * i), now + timedelta(minutes=10 * i + 5), f"B{i}: hold") for i in range(10)]
    for n, words in ((1, "45% now (1 battery not reading)."), (2, "45% now (2 batteries not reading).")):      # (#552)
        assert words in evening.preview_text(ev, now, now + timedelta(hours=24), soc=45.33, solar_kwh=None, cost=None, currency="£",
                                             not_reading=n)
    t = evening.preview_text(many, now, now + timedelta(hours=24), soc=None, solar_kwh=None, cost=0, currency="£")
    assert "(and 2 more on the Plan tab)" in t and "B9" not in t and "£" not in t and "% now" not in t
    assert "Nothing planned" in evening.preview_text([], now, now + timedelta(hours=24), soc=None, solar_kwh=None, cost=None, currency="£")
    # a charge's last half-hour at a lower power, and another battery's between: one line each; an hour's pause: two (#837)
    h = [now + timedelta(minutes=30 * k) for k in range(20)]
    t = evening.preview_text([PlanEvent(h[9], h[13], "A: charge"), PlanEvent(h[9], h[12], "B: charge"), PlanEvent(h[13], h[14], "A: charge"),
                              PlanEvent(h[16], h[17], "A: charge")], now, now + timedelta(hours=24), soc=None, solar_kwh=None, cost=None, currency="£")
    assert t == ("Tonight and tomorrow: A: charge Fri 00:30-Fri 03:00. B: charge Fri 00:30-Fri 02:00. A: charge Fri 04:00-Fri 04:30."), t
    paid = evening.preview_text([], now, now + timedelta(hours=24), soc=None, solar_kwh=None, cost=-0.5, currency="£")
    assert "about £0.50 paid to you" in paid and "£-" not in paid
    assert "Planned grid" not in evening.preview_text([], now, now + timedelta(hours=24), soc=None, solar_kwh=None, cost=-0.001, currency="£")


def test_plan_cost():
    a = [{"start": "2026-12-11T00:30:00+00:00", "end": "2026-12-11T01:00:00+00:00", "power_w": 2000, "price": 0.07},
         {"start": "2026-12-11T01:00:00+00:00", "end": "2026-12-11T01:30:00+00:00", "power_w": 2000, "price": None},
         {"start": "junk", "end": "x", "power_w": 1, "price": 1}, {"power_w": 1},
         {"start": "2026-12-11T01:00:00+00:00", "end": "2026-12-11T01:00:00+00:00", "power_w": 2000, "price": 9.0}]
    assert evening.plan_cost(a) == 0.07
    # two goals planning one battery's half-hour are one charge, at the larger power (#728); another battery's is its own
    both = [{**a[0], "device_id": "x"}, {**a[0], "device_id": "x", "power_w": 1000, "end": "2026-12-11T01:30:00+00:00"},
            {**a[0], "device_id": "y"}, {**a[0], "device_id": "x", "start": "2026-12-11T03:00:00+00:00", "end": "2026-12-11T03:30:00+00:00"}]
    assert evening.plan_cost(both) == pytest.approx(0.07 + 0.035 + 0.07 + 0.07, abs=0.006)
    assert evening.plan_cost([]) is None


# ---------------------------------------------------------------- heating as storage (#413)


def test_heat_phase():
    assert heatstore.phase(0.3, [], True, False) == heatstore.BOOST
    assert heatstore.phase(-0.01, [], False, True) == heatstore.BOOST
    assert heatstore.phase(None, [0.1] * 10, False, False) is None
    assert heatstore.phase(0.3, [0.3, 0.3], False, False) is None                  # too few prices ahead
    two_rate = [0.07] * 14 + [0.3] * 34
    assert heatstore.phase(0.3, two_rate, False, False) is None                     # a two-rate day has no dearest hours
    agile = [0.2] * 40 + [0.45] * 6 + [0.05] * 2
    assert heatstore.phase(0.45, agile, False, False) == heatstore.CUT
    assert heatstore.phase(0.22, agile, False, False) is None
    assert heatstore.phase(0.42, [0.29] * 42 + [0.42] * 6, False, False) is None    # a peak only a little over the rest ...
    assert heatstore.phase(0.42, [0.29] * 42 + [0.42] * 6, False, False, True) == heatstore.CUT    # ... typed as peak hours: cut
    assert heatstore.phase(-0.01, [], False, True, True) == heatstore.BOOST         # (paid to import wins)


def test_heat_step():
    B, C = heatstore.BOOST, heatstore.CUT
    want, held, skip = heatstore.step(50.0, None, B, None, 5, 2, 30, 53)
    assert want == 53 and held == heatstore.Held(50.0, 53, B) and skip is None        # raised, within its range
    assert heatstore.step(53.0, held, B, None, 5, 2, 30, 53) == (None, held, None)   # already there
    want, held2, _ = heatstore.step(53.0, held, C, None, 5, 2, 49, None)
    assert want == 49 and held2.base == 50.0 and held2.phase == C                     # straight to the dear hours: from the user's own
    assert heatstore.step(49.0, held2, None, None, 5, 2, None, None) == (50.0, None, None)    # put back
    assert heatstore.step(50.0, None, None, None, 5, 2, None, None) == (None, None, None)     # nothing held, nothing to do
    assert heatstore.step(55.0, held, B, None, 5, 2, None, None) == (None, None, B)   # changed by the user: theirs
    assert heatstore.step(55.0, None, B, B, 5, 2, None, None) == (None, None, B)      # ... until the period changes
    assert heatstore.step(55.0, None, None, B, 5, 2, None, None) == (None, None, None)
    assert heatstore.step(None, held, B, None, 5, 2, None, None) == (None, held, None)
    assert heatstore.step(50.0, None, C, None, 5, 0, None, None) == (None, None, None)     # lowering switched off
    assert heatstore.step(53.0, held, B, None, 0, 2, None, None) == (50.0, None, None)    # raising switched off: put back


def test_heat_device_rounding():
    B, C = heatstore.BOOST, heatstore.CUT
    want, held, _ = heatstore.step(20.5, None, C, None, 5, 2, 7, 30, 1.0)
    assert want == 19.0 and held.set_to == 19.0                                   # 18.5 to the thermostat's whole degrees
    assert heatstore.step(19.0, held, C, None, 5, 2, 7, 30, 1.0) == (None, held, None)
    h = heatstore.Held(20.5, 18.5, C)
    assert heatstore.step(18.33, h, C, None, 5, 2, None, None) == (None, h, None)  # 18.5 C through a F thermostat: still ours
    assert heatstore.step(18.33, h, None, None, 5, 2, None, None)[0] == 20.5     # ... and put back
    assert heatstore.step(17.5, h, C, None, 5, 2, None, None) == (None, None, C)  # a whole degree off: the user's
    assert heatstore.is_ours(19.4, heatstore.Held(20, 19, C), 1.0) and not heatstore.is_ours(19.6, heatstore.Held(20, 19, C), 1.0)
    assert heatstore.tolerance(None) == heatstore.OURS_TOL


def test_held_and_entities():
    assert heatstore.held_from({"base": 50, "set_to": 55, "phase": "boost"}) == heatstore.Held(50.0, 55.0, "boost")
    assert heatstore.held_from({"base": 50, "set_to": 55, "phase": "x"}) is None
    assert heatstore.held_from({"base": "nan", "set_to": 55, "phase": "cut"}) is None
    assert heatstore.held_from(None) is None


# ---------------------------------------------------------------- good time to use power (#414)


def test_next_cheap():
    now = datetime(2026, 12, 10, 20, 10, tzinfo=LON)

    def night(t):
        return t.hour >= 23 or t.hour < 5
    assert goodtime.next_cheap(now, night) == datetime(2026, 12, 10, 23, 0, tzinfo=LON)
    assert goodtime.next_cheap(now.replace(hour=23, minute=40), night) == datetime(2026, 12, 11, 23, 0, tzinfo=LON) \
        or goodtime.next_cheap(now.replace(hour=23, minute=40), night) is None
    assert goodtime.next_cheap(now, lambda t: None) is None


def test_green_and_surplus():
    now = datetime(2026, 12, 10, 12, tzinfo=LON)

    def inten(t):
        return 100 + ((t - now).total_seconds() / 1800) * 5
    assert goodtime.green_now(inten, now) is True
    assert goodtime.green_now(lambda t: 300 - ((t - now).total_seconds() / 1800) * 5, now) is False
    assert goodtime.green_now(lambda t: None, now) is None
    assert goodtime.green_now(lambda t: 100 if t == now else None, now) is None      # too little of a forecast
    assert goodtime.surplus(-500, None, None) is True and goodtime.surplus(100, 200, 100) is False and goodtime.surplus(0, 2000, 500) is True
    assert goodtime.surplus(None, 2000, 500) is True and goodtime.surplus(None, None, 500) is None
    # exporting from the batteries (paid export at a peak) is not spare solar (#610); solar exported beside it still is
    assert goodtime.surplus(-2500, 0, 400, battery_out_w=2900) is False
    assert goodtime.surplus(-2500, 900, 400, battery_out_w=2000) is True


# ---------------------------------------------------------------- dirty or shaded panels (#415)


def test_soiling_is_not_seen_in_a_forecast_that_is_often_wrong():
    """#883: clean panels, and a forecast 20 % out from day to day: hardly ever said to be dirty; 40 % less is seen."""
    import random
    r, today = random.Random(2), date(2026, 7, 1)

    def flagged(loss):
        rows = {(today - timedelta(days=i)).isoformat(): (10.0, 10 * max(0.1, r.gauss(1, 0.2)) * (1 - (loss if i <= 14 else 0))) for i in range(1, 57)}
        v = soiling.check(rows, today.isoformat())
        assert not (v["flagged"] and v["chance"]) and (v["flagged"] or v["chance"]) == (v["drop_pct"] >= 15)
        return v["flagged"]
    assert sum(flagged(0) for _ in range(400)) <= 2 and sum(flagged(0.4) for _ in range(100)) >= 85


def test_soiling():
    today = "2026-12-10"
    end = datetime(2026, 12, 9)
    rows = {}
    for i in range(56):
        d = (end - timedelta(days=i)).strftime("%Y-%m-%d")
        ratio = 0.7 if i < 14 else 0.9
        rows[d] = (10.0, 10.0 * ratio)
    rows[(end - timedelta(days=3)).strftime("%Y-%m-%d")] = (1.0, 0.5)               # a dull day: left out
    rows[(end - timedelta(days=4)).strftime("%Y-%m-%d")] = (None, 5.0)
    v = soiling.check(rows, today)
    assert v["recent"] == 0.7 and v["usual"] == 0.9 and v["drop_pct"] == 22.2 and v["flagged"] and len(v["weeks"]) == 8
    assert "22.2% less" in soiling.message(v)
    v = soiling.check({}, today)
    assert v["recent"] is None and v["drop_pct"] is None and not v["flagged"] and v["weeks"] == []


# ---------------------------------------------------------------- a charge reading that jumps or sticks (#416)


def test_gauge():
    g = gauge.GaugeWatch()
    assert g.observe("a", "2026-12-10", "10:00", 0.0, 31, 0, 10000) is None
    e = g.observe("a", "2026-12-10", "10:01", 10.0, 22, 50, 10000)
    assert e["kind"] == "jump" and e["from"] == 31 and e["to"] == 22
    assert g.observe("a", "2026-12-10", "10:02", 20.0, 20, 0, 10000) is None          # a step too small to be a jump
    assert g.observe("a", "2026-12-10", "10:10", 500.0, 10, 0, 10000) is None         # after a gap: not judged
    assert g.observe("a", "2026-12-10", "10:10", 600.0, None, 0, 10000) is None       # no reading: starts afresh
    assert g.observe("a", "2026-12-10", "10:10", 600.0, 5, -2000, 0) is None
    assert g.observe("a", "2026-12-10", "10:10", 610.0, 5, -2000, 10000) is None
    got = None
    for i in range(1, 130):                     # 2 kW out at a steady 5%: 2 kWh (20% of 10 kWh) after an hour
        got = g.observe("a", "2026-12-10", "10:20", 610.0 + 30 * i, 5, -2000, 10000) or got
    assert got and got["kind"] == "stuck" and got["kwh"] >= 2.0
    assert g.observe("a", "2026-12-10", "10:50", 610.0 + 30 * 130, 5, -2000, 10000) is None     # said once per spell
    assert g.observe("a", "2026-12-10", "10:51", 610.0 + 30 * 131, 4, -2000, 10000) is None     # moving again
    for i in range(40):                          # at the top a battery balances for hours at one level: not stuck
        assert g.observe("b", "2026-12-10", "11:00", 30.0 * i, 100, 150, 10000) is None
    for i in range(40):                          # a standby trickle is no flow
        assert g.observe("c", "2026-12-10", "11:00", 30.0 * i, 50, 40, 10000) is None
    for i in range(20):                          # a level refreshed slowly, catching up with what flowed meanwhile: no jump
        assert g.observe("d", "2026-12-10", "12:00", 30.0 * i, 50, 5000, 10000) is None
    assert g.observe("d", "2026-12-10", "12:10", 600.0, 58, 5000, 10000) is None
    assert [x["kind"] for x in g.view("a")] == ["jump", "stuck"]
    again = gauge.GaugeWatch(g.dump())
    assert again.events == g.events
    assert gauge.GaugeWatch({"events": [{"day": "junk", "kind": "jump"}, {"day": "2026-12-10", "kind": "x"}, "junk"]}).events == []
    assert gauge.GaugeWatch("junk").events == []
    g.forget("a")
    assert g.view("a") == []
    many = gauge.GaugeWatch()
    for i in range(100):
        many._add({"did": "a", "day": f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}", "kind": "jump"})
    assert len(many.events) <= gauge.MAX_EVENTS and len({e["day"] for e in many.events}) <= gauge.KEEP_DAYS
    assert "jumped from 31% to 22% at 10:01" in gauge.message("A", e) and "sat at 5%" in gauge.message("A", got)
    assert "about 0 kWh" in gauge.message("A", {"kind": "stuck", "from": 5})


# ---------------------------------------------------------------- alarm help (#417)


def test_alarm_help():
    assert set(X1_ALARMS.values()) <= set(HELP)           # every documented alarm has words
    assert explain("grid CT failure").startswith("This means a current clamp")
    assert explain("unknown") is None
    assert with_help("X1", "grid CT failure", False) == "X1 reports: grid CT failure."
    assert "What to do:" in with_help("X1", "grid CT failure", True)
    assert with_help("X1", "unknown", True) == "X1 reports: unknown."
    assert with_help("X1", FAULT, True).startswith("X1 reports a fault (its own status). This means")


# ---------------------------------------------------------------- who gets which messages (#418)


def test_routes():
    r = routes.parse("urgent: notify.mobile_app_a, notify.mobile_app_b, notify.mobile_app_a\n\nReports: pushover\n")
    assert r == {"urgent": ["notify.mobile_app_a", "notify.mobile_app_b"], "reports": ["pushover"]}
    for bad, words in (("urgent notify.x", "write it as"), ("loud: notify.x", "not a group"), ("urgent: notify.x\nurgent: notify.y", "twice"),
                       ("urgent: ", "at least one"), ("urgent: email.me", "not a notify service"),
                       ("urgent: " + ", ".join(f"notify.p{i}" for i in range(11)), "at most")):
        with pytest.raises(ValueError, match=words):
            routes.parse(bad)
    assert routes.group_of("offline:a") == "urgent" and routes.group_of("alarm:a:x") == "urgent"
    assert routes.group_of("event_low") == "headsups" and routes.group_of("event_preview") == "reports"
    assert routes.group_of("tariff_Go") == "tariff" and routes.group_of("billcheck") == "tariff" and routes.group_of("event_clocks") == "tariff" and routes.group_of("soiling") == "other"
    assert routes.group_of("event_weather_0123456789") == "weather" and routes.parse("weather: pushover") == {"weather": ["pushover"]}
    assert routes.targets(r, "offline:a", "notify.main", True) == (["notify.mobile_app_a", "notify.mobile_app_b"], False)
    assert routes.targets(r, "event_summary", "notify.main", False) == ([], True)
    assert routes.targets(r, "soiling", "notify.main", True) == (["notify.main"], True)
    assert routes.targets({}, "soiling", "", False) == ([], False)


# ---------------------------------------------------------------- the year in review (#419)


def test_year():
    led = {"2026-01-05": {"charged": 10, "discharged": 9, "cost": 1, "value": 4, "bought": 1},
           "2026-02-05": {"charged": 5, "discharged": 4, "cost": 1, "value": 2, "bought": 1},
           "2026-03-05": {"charged": 5, "discharged": 4, "cost": 1, "value": 5, "bought": 1}}
    daily = {"2026-01-05": {"pv": 5, "export": 1, "import": 3, "import_cheap": 2, "import_known": 3},
             "2026-02-05": {"pv": 2, "export": 0, "import": 4, "import_cheap": 1, "import_known": 4}}
    a = yearly.MonthArchive()
    a.update(["2026-01", "2026-02", "2026-03", "2026-04"], led, daily, 10000, lambda m: 2.5 if m == "2026-01" else None)
    assert set(a.months) == {"2026-01", "2026-02", "2026-03"} and "text" not in a.months["2026-01"] and a.months["2026-01"]["co2_kg"] == 2.5
    a.months["2026-02"]["days"] = 25                      # a month whose days aged out keeps what was kept
    a.update(["2026-02"], led, daily, 10000)
    assert a.months["2026-02"]["days"] == 25
    for k in ("2026-01", "2026-03"):
        a.months[k]["days"] = 30
    r = a.year("2026", "£")
    assert r["saved"] == 8.0 and r["months"] == 3 and r["co2_kg"] == 2.5 and r["cycles"] == 1.7 and r["self_use_pct"] == 86
    assert r["best"] == {"month": "2026-03", "saved": 4.0} and r["worst"] == {"month": "2026-02", "saved": 1.0}
    from core.monthly import money
    assert (money(-3.2, "£"), money(-0.004, "£"), money(12.345, "€")) == ("-£3.20", "£0.00", "€12.35")      # (#576)
    assert "Best month March 2026" in r["text"] and "weakest " in r["text"] and "2026-0" not in r["text"] and "avoided about 2.5 kg of CO2" in r["text"] and "Solar: 7 kWh" in r["text"]
    assert a.year("2025", "£") is None
    a.months["2026-01"]["pv_used_kwh"] = 4                 # clipped solar left out, as each month's own share is
    del a.months["2026-02"]["pv_used_kwh"]                 # (a month kept before it was recorded: all its solar)
    assert a.year("2026", "£")["self_use_pct"] == 83
    b =yearly.MonthArchive({"2026-05": {"month": "2026-05", "days": 3, "saved": 1}, "junk": {}, "2026-06": "x"})
    assert list(b.months) == ["2026-05"] and "(1 month recorded)" in b.year("2026", "£")["text"]
    assert "Grid:" not in b.year("2026", "£")["text"] and "Grid:" in r["text"]                  # (no grid reading: nothing counted, #836)
    b.months["2026-05"]["co2_kg"] = -3
    assert "added about 3 kg of CO2" in b.year("2026", "£")["text"]
    del b.months["2026-05"]["co2_kg"]
    r = b.year("2026", "£")
    assert r["best"] is None and r["worst"] is None and r["co2_kg"] is None and r["cycles"] is None and "Solar" not in r["text"]
    c = yearly.MonthArchive({f"{2020 + i // 12}-{1 + i % 12:02d}": {"days": 1} for i in range(40)})
    c.update(["2026-01"], led, daily, 0)
    assert len(c.months) == yearly.KEEP_MONTHS
    assert yearly.MonthArchive("junk").months == {}


def test_damaged_saves_load_without_breaking_the_views():
    """A damaged or hand-edited save (#440): the year, charge-reading events and Octopus prices load what reads, and the
    views built from them do not fail."""
    a = yearly.MonthArchive({"2026-05": {"days": "x", "saved": "bad", "pv_kwh": None, "cycles": "z", "co2_kg": None},
                             "2026-06": {"days": 25, "saved": 2, "cycles": 1.5}, "2026-13": {"days": 1}, "abcd-ef": {}})
    assert set(a.months) == {"2026-05", "2026-06"} and a.months["2026-05"]["month"] == "2026-05"
    assert a.months["2026-05"]["days"] == 0 and a.months["2026-05"]["saved"] == 0.0 and "cycles" not in a.months["2026-05"]
    r = a.year("2026", "£")
    assert r["saved"] == 2.0 and r["cycles"] == 1.5 and r["co2_kg"] is None and r["best"] == {"month": "2026-06", "saved": 2.0}
    g = gauge.GaugeWatch({"events": [{"day": "2026-01-01", "kind": "jump"},                       # no battery, time or levels
                                     {"did": "a", "day": "2026-01-02", "at": "10:00", "kind": "stuck", "from": "x", "to": 50},
                                     {"did": "a", "day": "2026-01-03", "at": "11:00", "kind": "jump", "from": 30, "to": 20}]})
    assert [e["day"] for e in g.events] == ["2026-01-02", "2026-01-03"] and g.events[0]["kwh"] == 0.0 and "kwh" not in g.events[1]
    assert "sat at 0%" in gauge.message("A", g.events[0]) and "from 30% to 20%" in gauge.message("A", g.events[1])
    live = octopus_live.clean({"region": "C", "day": "2026-12-01", "at": 5, "tariffs": {
        "Octopus Go": {"peak": "0.27", "cheap": 0.085, "windows": [["00:30", "05:30"], ["x"]], "standing": "junk", "product": "GO-1"},
        "Octopus Flux": {"peak": 0.3, "cheap": 0.18, "windows": [["02:00", "05:00"]], "dear": 0.42, "dear_windows": "x"},
        "Cosy Octopus": {"peak": "x"}, "Made Up": {"peak": 0.1}, "Flexible Octopus": "x"}})
    assert set(live) == {"region", "day", "tariffs"} and set(live["tariffs"]) == {"Octopus Go", "Octopus Flux"}
    assert live["tariffs"]["Octopus Go"] == {"peak": 0.27, "cheap": 0.085, "windows": [["00:30", "05:30"]], "standing": None, "product": "GO-1"}
    assert "dear" not in live["tariffs"]["Octopus Flux"]
    assert octopus_live.lines(live["tariffs"]) == ["Octopus Go; peak=0.27; cheap=0.085; window=00:30-05:30",
                                                   "Octopus Flux; peak=0.3; cheap=0.18; window=02:00-05:00"]
    full = {"peak": 0.3, "cheap": 0.18, "windows": [["02:00", "05:00"]], "dear": 0.42, "dear_windows": [["16:00", "19:00"]], "standing": 0.5}
    assert octopus_live.clean({"tariffs": {"Octopus Flux": full}})["tariffs"]["Octopus Flux"] == full
    assert octopus_live.clean(None) == {} and octopus_live.clean({"tariffs": "x"}) == {}


# ---------------------------------------------------------------- the setup copy (#420)


def test_setup_copy():
    devs = [{"device_id": "a1", "name": "Garage", "kind": "anker_x1", "connection": {"host": "10.0.0.9", "secret_key": "s"}},
            {"device_id": "b1", "name": "Loft", "kind": "ecoflow_stream"}, {"device_id": "c1", "name": "Shed", "kind": "anker_e5000_pro"}, "junk"]
    out = setup_copy.export_setup(devs, [{"id": "s", "device_ids": ["a1"]}], [{"id": "g", "device_ids": ["a1", "b1"]}], [{"name": "x"}],
                                  {"pushover_user": "u", "pushover_token": "t", "currency": "£", "zero_import_device": "b1"})
    assert setup_copy.is_setup(out) and not setup_copy.is_setup({"homepower_export": 1})
    assert "10.0.0.9" not in str(out) and "secret_key" not in str(out) and "pushover_user" not in out["settings"]
    assert out["batteries"][0] == {"device_id": "a1", "name": "Garage", "kind": "anker_x1"}
    ours = [{"device_id": "x9", "name": "garage ", "kind": "anker_x1"}, {"device_id": "y9", "name": "Main", "kind": "ecoflow_stream"}, {"name": "no id"}]
    assert setup_copy.match(out["batteries"] + ["junk"], ours) == {"a1": "x9", "b1": "y9"}       # by name, then the only one of a kind
    data, notes = setup_copy.remap({**out, "schedules": [*out["schedules"], {"id": "lost", "device_ids": ["c1"]}, {"id": "all", "device_ids": []}, "junk"]}, ours)
    assert data["devices"] == [] and data["settings"]["zero_import_device"] == "y9"
    assert [s["device_ids"] for s in data["schedules"]] == [["x9"], []] and data["goals"][0]["device_ids"] == ["x9", "y9"]
    assert any("lost" in n and "Shed" in n for n in notes) and any("batteries not found here" in n and "Shed" in n for n in notes)
    data, notes = setup_copy.remap({**out, "goals": [{"id": "g", "device_ids": ["a1", "c1"]}], "settings": {"zero_import_device": "c1"}}, ours)
    assert data["goals"][0]["device_ids"] == ["x9"] and any("Shed left out" in n for n in notes) and "zero_import_device" not in data["settings"]
    data, _ = setup_copy.remap({"homepower_export": 1, "kind": "homepower_setup", "settings": "junk"}, [])
    assert data["settings"] == {} and data["schedules"] == [] and data["goals"] == []
    here = {"sensor.grid", "notify.anna"}
    kept, notes = setup_copy.drop_missing({"grid_import_entity": "sensor.grid", "rates_entity": "sensor.gone", "event_entity": "event.a, sensor.grid",
                                           "notify_service": "notify.ben", "notify_routes": "urgent: notify.anna, pushover\nreports: notify.carl",
                                           "currency": "£"}, ("grid_import_entity", "rates_entity", "event_entity", "forecast_entity"),
                                          here.__contains__, here.__contains__)
    assert kept == {"grid_import_entity": "sensor.grid", "currency": "£"}, kept
    assert len(notes) == 4 and "sensor.gone" in notes[0] and "event.a" in notes[1] and "notify.ben" in notes[2] and "notify.carl" in notes[3]
    kept, notes = setup_copy.drop_missing({"notify_routes": "urgent: pushover", "notify_service": "notify.anna"}, (), here.__contains__, here.__contains__)
    assert notes == [] and kept["notify_routes"] == "urgent: pushover"
    rules = [{"entity": "sensor.grid", "block": "charge"}, {"entity": "sensor.ev", "block": "both"}, {"entity": ""}]
    for given in (rules, __import__("json").dumps(rules)):         # load rules name entities too (#441): as a list, or JSON text
        kept, notes = setup_copy.drop_missing({"load_rules": given}, (), here.__contains__, here.__contains__)
        assert kept["load_rules"] == [rules[0], rules[2]] and notes == ["settings: load_rules for sensor.ev left out (not in this Home Assistant)"]
    for given in (rules[:1], "", "not json", 5):
        kept, notes = setup_copy.drop_missing({"load_rules": given}, (), here.__contains__, here.__contains__)
        assert kept["load_rules"] == given and notes == []
    two = [{"device_id": "p", "name": "P", "kind": "k"}, {"device_id": "q", "name": "Q", "kind": "k"}]
    assert setup_copy.match(two, [{"device_id": "z", "name": "Z", "kind": "k"}]) == {}            # two of a kind: no guess
    # several of the same name (#1327): in order where both sides have as many, the same id first, else no guess
    def named(*ids):
        return [{"device_id": i, "name": " Anker" if i[-1] == "2" else "anker", "kind": "k"} for i in ids]
    assert setup_copy.match(named("a1", "a2"), named("x1", "x2")) == {"a1": "x1", "a2": "x2"}
    assert setup_copy.match(named("a1", "a2"), named("a2", "a1")) == {"a1": "a1", "a2": "a2"}
    assert setup_copy.match(named("a1", "a2"), named("a2", "x1")) == {"a2": "a2", "a1": "x1"}
    assert setup_copy.match(named("a1", "a2"), named("a1")) == {"a1": "a1"} and setup_copy.match(named("a1", "a2"), named("x1")) == {}
    assert setup_copy.match(named("a1"), named("x1", "x2")) == {} and setup_copy.match(named("a1"), named("x2")) == {"a1": "x2"}
    bare = [{"device_id": "a", "kind": "k"}], [{"device_id": "b", "name": "", "kind": "other"}]         # no name is no match
    assert setup_copy.match(*bare) == {}


# ---------------------------------------------------------------- the settings


def test_settings():
    ok = clean({"bill_kwh_entity": "sensor.import_today", "bill_cost_entity": "sensor.cost", "bill_standing": "0.45", "bill_drift_pct": "",
                "octopus_region": "c", "preview_time": "20:00", "heat_entities": "water_heater.tank, climate.hall", "heat_boost_c": "",
                "heat_cut_c": "1.5", "good_time_sensors": "on", "soiling_watch": True, "gauge_watch": True, "alarm_help": True,
                "notify_routes": "urgent: notify.mobile_app_a", "year_report": True})
    assert ok["octopus_region"] == "C" and ok["bill_drift_pct"] == 10 and ok["heat_boost_c"] == 5.0 and ok["bill_standing"] == 0.45
    s = build(ok)
    assert s.octopus_region == "C" and s.preview_time.hour == 20 and s.heat_entities == ("water_heater.tank", "climate.hall")
    assert s.heat_cut_c == 1.5 and s.notify_routes == {"urgent": ["notify.mobile_app_a"]} and s.good_time_sensors and s.year_report
    assert s.bill_drift_pct == 10 and s.alarm_help and s.soiling_watch and s.gauge_watch
    for bad, words in (({"bill_kwh_entity": "switch.x"}, "reads a sensor"), ({"bill_drift_pct": 0}, "1-100"), ({"bill_standing": -1}, "negative"),
                       ({"octopus_region": "I"}, "one letter"), ({"octopus_region": "AB"}, "one letter"), ({"preview_time": "25:00"}, "not a time"),
                       ({"heat_entities": "switch.boiler"}, "water_heater"), ({"heat_entities": ",".join(f"climate.r{i}" for i in range(11))}, "at most 10"),
                       ({"heat_boost_c": 25}, "0-20"), ({"notify_routes": "loud: notify.x"}, "who gets which"),
                       ({"heat_entities": "Boiler"}, "is not a Home Assistant entity")):
        with pytest.raises(SettingsError, match=words):
            clean(bad)
    s = build({"preview_time": "junk", "notify_routes": "junk", "heat_boost_c": "junk", "octopus_region": "c"})
    assert s.preview_time is None and s.notify_routes == {} and s.heat_boost_c == 5.0 and s.octopus_region == "C"
    s = build({"heat_boost_c": 0, "heat_cut_c": 0, "bill_drift_pct": 0})
    assert s.heat_boost_c == 0.0 and s.heat_cut_c == 0.0 and s.bill_drift_pct == 10
    assert clean({"load_rules": "[]"})["load_rules"] == []                       # (rules given as text)
    off = build({})
    assert not off.bill_kwh_entity and off.preview_time is None and off.heat_entities == () and not off.good_time_sensors and off.notify_routes == {}


def test_a_battery_hovering_at_one_level_is_not_a_stuck_gauge():
    """Charging and discharging by turns: energy flows, but on balance none that the level should show (#735)."""
    g = gauge.GaugeWatch()
    for i in range(3 * 1440):                                          # twelve hours at +/-600 W, four minutes each way
        assert g.observe("a", "2026-05-01", "12:00", i * 10.0, 50, 600.0 if (i // 24) % 2 else -600.0, 10_000) is None
    out = [g.observe("a", "2026-05-01", "12:00", 43_200 + i * 10.0, 50, -1000.0, 10_000) for i in range(900)]
    found = [e for e in out if e]
    assert len(found) == 1 and found[0]["kind"] == "stuck" and 1.9 < found[0]["kwh"] < 2.1


def test_the_savings_rate_of_a_whole_year():
    """#1334: twelve whole months before this one, or no rate."""
    a = yearly.MonthArchive()
    for i in range(14):
        a.months[f"{2025 + i // 12}-{1 + i % 12:02d}"] = {"days": 20, "saved": 1000.0 if i in (0, 13) else 20.0 * i}        # 01-2025 to 02-2026
    assert a.year_rate("2026-02") == pytest.approx(sum(range(1, 13)) / 12)        # (not this month's, nor that of a year ago)
    assert a.year_rate("2026-04") is None                                             # (nothing for March)
    a.months["2025-07"]["days"] = 19
    assert a.year_rate("2026-02") is None


def test_evening_preview_gives_local_times_in_summer():
    """The cheap half-hours come in UTC: read as they are, the cheap rate was an hour early all summer (#901)."""
    now = datetime(2027, 7, 1, 20, 0, tzinfo=ZoneInfo("Europe/London"))
    start = datetime(2027, 7, 1, 23, 30, tzinfo=timezone.utc)            # 00:30 in the UK, the next day
    text = evening.preview_text([PlanEvent(start, start + timedelta(hours=4), CHEAP)], now, now + timedelta(hours=24), soc=None, solar_kwh=None,
                        cost=None, currency="£")
    assert "Cheap rate Fri 00:30-Fri 04:30." in text, text


def test_which_messages_wait_for_the_morning():
    from core.routes import for_the_morning
    assert for_the_morning("fullcharge:a") and for_the_morning("capacity") and for_the_morning("tariffdrift") and for_the_morning("billcheck")      # (#899)
    assert not for_the_morning("offline:a") and not for_the_morning("event_low")


def test_the_preview_counts_what_the_house_takes_before_the_charge():
    """#931: the plan at 18:00 buys only what is missing at 18:00; the night charge was up to seven times that."""
    now = datetime(2026, 12, 10, 18, tzinfo=LON)
    row = {"start": (now + timedelta(hours=5, minutes=30)).isoformat(), "end": (now + timedelta(hours=6)).isoformat(), "power_w": 2000, "price": 0.10}
    asked: list[float] = []

    def use(h):
        asked.append(h)
        return 3600.0
    # two batteries of the same size, both filled: 3.6 kWh / 0.9 out of them, bought back at / 0.9
    both = [(5000.0, 0.0, 5000.0), (5000.0, 0.0, 5000.0)]
    assert evening.refill_cost([row], now, use, both, 1.0, 0.9) == pytest.approx(3.6 / 0.81 * 0.10) and asked == [5.5]
    assert evening.refill_cost([row], now, use, both[:1], 0.5, 1.0) == pytest.approx(0.18)            # a goal fills one of the two
    assert evening.refill_cost([row], now, use, [(1000.0, 0.0, 5000.0)], 1.0, 1.0) == pytest.approx(0.10)     # no more than is stored
    assert evening.refill_cost([row], now, use, [(5000.0, 3000.0, 5000.0)], 1.0, 1.0) == pytest.approx(0.06)  # above the target first
    assert evening.refill_cost([row], now, lambda _h: None, both, 1.0, 1.0) is None
    assert evening.refill_cost([row], now, use, [], 0.0, 1.0) == 0.0
    assert evening.refill_cost([{**row, "price": None}], now, use, both, 1.0, 1.0) == 0.0
    assert evening.refill_cost([row], now + timedelta(hours=5, minutes=30), use, both, 1.0, 1.0) == 0.0      # under way

    def text(cost, before):
        return evening.preview_text([], now, now + timedelta(hours=24), soc=None, solar_kwh=None, cost=cost, currency="£", before=before)
    assert "about £0.70, with what the house usually uses before it." in text(0.1, 0.6)
    assert "about £0.10 for what is missing now; what the house uses before then comes on top." in text(0.1, None)
    assert "about £0.10." in text(0.1, 0.0) and "Planned grid" not in text(None, 0.6)
    assert "about £0.70 paid to you, with what" in text(-0.1, -0.6)


def test_money_limits_follow_the_currency():
    """An ordinary day costs hundreds of yen, and a kWh thousands of dong: no misread and no typing mistake (#1310)."""
    from core.billcheck import BillLog
    from core.rates import small_unit
    from core.settings import SettingsError, clean
    from core.tariffs import parse_tariffs

    assert small_unit(" JPY ") and small_unit("Ft") and not small_unit("£") and not small_unit(None)
    for small, rise, counted in ((False, 90.0, 90.0), (False, 480.0, 0.0), (True, 480.0, 480.0), (True, 300_000.0, 300_000.0), (True, 2e6, 0.0)):
        b = BillLog()
        b.add_supplier("2026-12-01", "cost", 1000.0, 23, small)
        b.add_supplier("2026-12-02", "cost", 1000.0 + rise, 0, small)
        assert b.days["2026-12-02"]["sup_cost"] == counted, (small, rise)
    b = BillLog()
    b.add_supplier("2026-12-01", "kwh", 10.0, 23, True)
    b.add_supplier("2026-12-02", "kwh", 490.0, 0, True)
    assert b.days["2026-12-02"]["sup_kwh"] == 0.0                # (energy is energy everywhere)
    evn = "EVN; peak=3151"
    assert parse_tariffs(evn, True)[0]["peak"] == 3151
    for text, small_units in ((evn, False), ("Slip; peak=1e9", True)):
        with pytest.raises(ValueError, match="within"):
            parse_tariffs(text, small_units)
    assert clean({"compare_tariffs": evn}, "₫")["compare_tariffs"] == evn == clean({"compare_tariffs": evn, "currency": "vnd"})["compare_tariffs"]
    for raw, saved in (({}, ""), ({}, "£"), ({"currency": "£"}, "₫")):
        with pytest.raises(SettingsError, match="within"):
            clean({"compare_tariffs": evn, **raw}, saved)

def test_a_suppliers_cost_is_read_in_every_unit_prices_are():
    """One list of hundredths for both (#1311)."""
    from core.billcheck import money_from
    from core.rates import HUNDREDTHS, unit_kind

    for u in (*HUNDREDTHS, "GBp", " Rp ", "Öre"):
        assert money_from("250", u) == 2.5 and unit_kind(f"{u}/kWh") == "pence", u
    for u in ("GBP", "gbp", "£", "CHF", "zł", "kr"):
        assert money_from("250", u) == 250.0 and unit_kind(f"{u} / kWh") == "main", u
    assert money_from("250", None) == 250.0 and unit_kind("/kWh") is None and unit_kind("p/MWh") == "main"
