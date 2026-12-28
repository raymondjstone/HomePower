"""A third, peak rate and its hours (#421): Octopus Flux, Cosy, 100Green and the like have a cheap night, a standard day and a
dear evening peak (16:00-19:00, say) to keep off the grid."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from core.rates import RateTable, Slot
from core.settings import SettingsError, build, clean
from core.tariff_guess import KNOWN, comparison_lines
from core.tariffs import compare, parse_tariffs

UK = ZoneInfo("Europe/London")


def flux(**kw):
    return RateTable(peak=0.30, offpeak=0.18, offpeak_start=time(2), offpeak_end=time(5), dear=0.42,
                     dear_windows=[(time(16), time(19))], **kw)


def test_the_peak_rate_is_charged_in_its_hours_and_the_standard_and_cheap_ones_elsewhere():
    r = flux()
    day = datetime(2026, 12, 11, tzinfo=UK)
    assert r.price_at(day.replace(hour=3)) == 0.18 and r.price_at(day.replace(hour=12)) == 0.30
    assert r.price_at(day.replace(hour=16)) == 0.42 and r.price_at(day.replace(hour=18, minute=59)) == 0.42
    assert r.price_at(day.replace(hour=19)) == 0.30
    assert r.in_dear_window(time(17)) and not r.in_dear_window(time(15, 59)) and not r.in_cheap_window(time(17))
    prices = [s.price for s in r.slots_between(day, day + timedelta(days=1))]
    assert prices.count(0.42) == 6 and prices.count(0.18) == 6 and prices.count(0.30) == 36


def test_peak_hours_typed_across_cheap_ones_win():
    r = RateTable(peak=0.30, offpeak=0.10, offpeak_start=time(15), offpeak_end=time(17), dear=0.45, dear_windows=[(time(16), time(19))])
    day = datetime(2026, 12, 11, tzinfo=UK)
    assert r.price_at(day.replace(hour=15)) == 0.10 and r.price_at(day.replace(hour=16)) == 0.45


def test_a_peak_rate_alone_prices_only_its_hours_and_a_sensor_s_prices_win():
    day = datetime(2026, 12, 11, tzinfo=UK)
    r = RateTable(dear=0.40, dear_windows=[(time(16), time(19))])
    assert r.price_at(day.replace(hour=17)) == 0.40 and r.price_at(day.replace(hour=12)) is None
    assert [s.price for s in r.slots_between(day, day + timedelta(days=1))] == [0.40] * 6
    known = Slot(day.replace(hour=16).astimezone(timezone.utc), day.replace(hour=16, minute=30).astimezone(timezone.utc), 0.55)
    r = RateTable([known], dear=0.40, dear_windows=[(time(16), time(19))])
    assert r.price_at(day.replace(hour=16, minute=10)) == 0.55 and r.price_at(day.replace(hour=16, minute=40)) == 0.40
    # the hours with no price (a rates sensor gives them): marked, nothing priced
    r = RateTable(peak=0.30, dear_windows=[(time(16), time(19)), (time(9), time(9))])
    assert r.dear_windows == [(time(16), time(19))] and r.price_at(day.replace(hour=17)) == 0.30


def test_the_panel_is_told_whether_it_is_peak_now_and_until_when_or_when_the_next_begins():
    r = flux()
    day = datetime(2026, 12, 11, tzinfo=UK)
    assert RateTable(peak=0.3).dear_view(day) is None
    v = r.dear_view(day.replace(hour=17, minute=10))
    assert v == {"now": True, "until": day.replace(hour=19).isoformat(), "hours": ["16:00-19:00"], "price": 0.42}
    v = r.dear_view(day.replace(hour=12))
    assert v["now"] is False and v["next"] == day.replace(hour=16).isoformat()
    assert r.dear_view(day.replace(hour=20))["next"] == (day + timedelta(days=1)).replace(hour=16).isoformat()
    # back-to-back peak hours, one through midnight: one stretch
    r = RateTable(dear=0.5, dear_windows=[(time(22), time(1)), (time(16), time(22))])
    v = r.dear_view(day.replace(hour=17))
    assert v["until"] == (day + timedelta(days=1)).replace(hour=1).isoformat() and v["hours"] == ["16:00-22:00", "22:00-01:00"]
    # peak round the clock: stops looking after a day
    r = RateTable(dear=0.5, dear_windows=[(time(0), time(12)), (time(12), time(0))])
    assert r.dear_view(day.replace(hour=5))["now"] is True


def test_the_settings_take_a_peak_rate_its_hours_and_export_prices_for_the_peak_and_cheap_hours():
    out = clean({"price_dear": "0.42", "dear_windows": " 16:00-19:00 ", "export_price_dear": "0.30", "export_price_cheap": "0.10"})
    assert out == {"price_dear": 0.42, "dear_windows": "16:00-19:00", "export_price_dear": 0.30, "export_price_cheap": 0.10}
    s = build(out)
    assert s.price_dear == 0.42 and s.dear_windows == [(time(16), time(19))] and s.export_price_dear == 0.30 and s.export_price_cheap == 0.10
    assert clean({"price_dear": ""}) == {"price_dear": None}
    for bad in ("16:00", "16:00-16:00", "tea time"):
        with pytest.raises(SettingsError):
            clean({"dear_windows": bad})
    assert build({}).dear_windows == [] and build({}).price_dear is None
    for k in ("price_dear", "export_price_dear"):
        with pytest.raises(SettingsError, match="needs the peak hours"):
            clean({k: "0.42", "dear_windows": ""})
    assert clean({"price_dear": "", "dear_windows": ""}) == {"price_dear": None, "dear_windows": ""}


def test_compared_tariffs_can_have_a_peak_rate_in_its_hours():
    rows = parse_tariffs("Flux; peak=0.30; cheap=0.18; window=02:00-05:00; dear=0.42; dear_window=16:00-19:00\nFlat; peak=0.30")
    assert rows[0]["dear"] == 0.42 and rows[0]["dear_windows"] == [(time(16), time(19))] and rows[1]["dear"] is None
    imp = [0.0] * 48
    imp[4] = 1.0          # 02:00, cheap
    imp[24] = 1.0         # 12:00, standard
    imp[33] = 1.0         # 16:30, peak
    res = compare({"2026-12-10": {"imp": imp, "exp": [0.0] * 48}}, rows)
    by = {t["name"]: t["import_cost"] for t in res["tariffs"]}
    assert by == {"Flux": 0.9, "Flat": 0.9}
    assert res["monthly"]["totals"] == {"Flux": [0.9], "Flat": [0.9]}
    for bad, says in (("X; peak=0.3; dear=0.4", "dear=... and dear_window"), ("X; peak=0.3; dear_window=16:00-19:00", "dear=... and dear_window"),
                      ("X; peak=0.3; dear=0.4; dear_window=16:00-16:00", "different times"), ("X; peak=0.3; dear=nan; dear_window=16:00-19:00", "a number"),
                      ("X; peak=0.3; dear=5000; dear_window=16:00-19:00", "within"), ("X; peak=0.3; dear=0.4; dear_window=4pm", "'4pm' is not a time range"),
                      ("X; peak=0.3x; dear=0.4; dear_window=16:00-19:00", "peak=0.3x is not a number"),
                      ("X; peak=0.3; tea=1", "dear_window")):
        with pytest.raises(ValueError, match=says):
            parse_tariffs(bad)


def test_the_ready_made_lines_carry_the_peak_rate_yours_and_flux_s():
    text = comparison_lines(0.30, 0.18, [("02:00", "05:00")], current_dear=0.42, current_dear_windows=[("16:00", "19:00")])
    rows = parse_tariffs(text)
    mine = rows[0]
    assert mine["name"] == "My tariff" and mine["dear"] == 0.42 and mine["dear_windows"] == [(time(16), time(19))]
    fl = next(r for r in rows if r["name"] == "Octopus Flux")
    assert fl["dear"] is not None and fl["dear_windows"] == [(time(16), time(19))]
    assert any(k.dear is None for k in KNOWN)
    assert "dear" not in comparison_lines(0.30, current_dear=0.42).split("\n")[0]      # a price without its hours: left out


def test_the_what_if_prices_the_peak_hours_at_the_peak_rate_and_never_tops_up_in_them():
    from core.whatif import simulate
    load = [0.0] * 48
    load[33] = 1.0                                   # 16:30: 1 kWh, the battery empty
    days = {"2026-12-10": {"load": load, "pv": [0.0] * 48}}
    flux_t = parse_tariffs("F; peak=0.30; cheap=0.10; window=16:00-17:00; dear=0.50; dear_window=16:00-19:00")[0]
    r = simulate(days, flux_t, 10, 5, reserve_pct=0, cheap_pct=100)
    assert r == {"cost": 0.5, "import_kwh": 1.0, "export_kwh": 0.0}     # peak, not cheap: no top-up, the peak rate


def test_cheap_hours_typed_across_priced_peak_hours_are_not_cheap_there_and_end_where_the_peak_begins():
    day = datetime(2026, 12, 11, tzinfo=UK)
    r = RateTable(peak=0.30, offpeak=0.10, offpeak_start=time(13), offpeak_end=time(17), dear=0.45, dear_windows=[(time(16), time(19))])
    assert r.in_cheap_window(time(15)) and not r.in_cheap_window(time(16, 30))
    assert r.cheap_window_end(day.replace(hour=14)) == day.replace(hour=16)
    assert r.cheap_window_end(day.replace(hour=16, minute=30)) is None
    assert r.next_cheap_end(day.replace(hour=12)) == day.replace(hour=16)
    # peak hours with no price (a rates sensor prices them): the cheap hours typed stand as they are
    r = RateTable(peak=0.30, offpeak=0.10, offpeak_start=time(13), offpeak_end=time(17), dear_windows=[(time(16), time(19))])
    assert r.in_cheap_window(time(16, 30)) and r.cheap_window_end(day.replace(hour=14)) == day.replace(hour=17)
    # back-to-back cheap windows still count as one
    r = RateTable(peak=0.30, offpeak=0.10, offpeak_start=time(1), offpeak_end=time(3), extra_windows=[(time(3), time(5))], dear=0.4,
                  dear_windows=[(time(16), time(19))])
    assert r.cheap_window_end(day.replace(hour=2)) == day.replace(hour=5)


def test_compared_tariff_hours_read_as_the_settings_boxes_read_them():
    from core.tariffs import parse_tariffs
    t = parse_tariffs("Go; peak=0.28; cheap=0.08; window=00.30 to 05.30; dear=0.4; dear_window=16:00-19:00, 22:00-24:00")[0]
    assert t["windows"] == [(time(0, 30), time(5, 30))] and t["dear_windows"] == [(time(16), time(19)), (time(22), time(0))]


def test_times_as_people_type_them():
    """#942"""
    from datetime import time
    import pytest
    from core.settings import SettingsError, _t, parse_windows
    for v, h, m in (("7", 7, 0), ("07:30", 7, 30), ("7.30", 7, 30), ("7:5", 7, 5), ("7 : 30", 7, 30), ("7: 30", 7, 30), ("7 .30", 7, 30), ("7:30 a. m.", 7, 30), ("0730", 7, 30), ("730", 7, 30), ("7:30:15", 7, 30), ("07:30:15.5", 7, 30), (" 23:30 ", 23, 30),
                    ("7pm", 19, 0), ("7:30 AM", 7, 30), ("12am", 0, 0), ("12pm", 12, 0), ("12:15 a.m.", 0, 15), ("24:00", 0, 0), ("24", 0, 0), ("0", 0, 0)):
        assert _t(v) == time(h, m), v
    for v in ("24:01", "25:00", "7:60", "-1", "7h30", "13pm", "0am", "pm", "12345", "7:", "noon", "7:30 xm", "٧"):
        with pytest.raises(SettingsError, match="is not a time"):
            _t(v)
    assert parse_windows("4pm-7pm, 0-7; 22:00 to 24:00") == [(time(16), time(19)), (time(0), time(7)), (time(22), time(0))]
    assert parse_windows("13 : 00 - 16: 30") == [(time(13), time(16, 30))]       # accepted before #942: a saved one still is
    for v in ("4-7pm", "4pm-7", "4pm to 7:00"):
        with pytest.raises(SettingsError, match="on one end only"):
            parse_windows(v)


def test_a_time_is_kept_as_the_time_box_shows_it():
    # 23.30 kept as written left the box on the Settings page empty, and saving the page then removed it (#976)
    from core.settings import clean

    for typed, kept in (("23.30", "23:30"), ("7:5", "07:05"), ("7", "07:00"), ("4pm", "16:00"), ("23:30:00", "23:30"), ("24:00", "00:00"), ("", "")):
        assert {k: clean({k: typed})[k] for k in ("offpeak_start", "daily_summary_time", "preview_time")} == dict.fromkeys(("offpeak_start", "daily_summary_time", "preview_time"), kept)
