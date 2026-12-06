"""The tariff's levels and times from a price sensor's history (#280)."""
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from core.tariff_bands import _windows, bands

LON = ZoneInfo("Europe/London")


def at(d, h, m=0):
    return datetime(2026, 11, d, h, m, tzinfo=LON)


def e7_samples(lates=None):
    """Economy-7-like: 13.58p from 23:30, 28.86p from 07:30, as DCC data reports it (a few minutes late, once 32)."""
    out = [(at(24, 12), 0.2886)]
    for d in range(24, 30):
        late = (lates or {}).get(d, 2)
        out += [(at(d, 23, 30) + timedelta(minutes=late), 0.1358), (at(d + 1, 7, 33), 0.2886)]
        out += [(at(d + 1, 12, 3), None), (at(d + 1, 12, 4), 0.2886)]          # the sensor drops out now and then
    return out


def test_two_rates_from_late_dcc_data():
    b = bands(e7_samples({27: 32}), at(30, 14), LON)
    assert [lv["price"] for lv in b["levels"]] == [0.1358, 0.2886] and not b["varies"]
    cheap, peak = b["levels"]
    assert cheap["windows"] == [["23:30", "07:30"]] and cheap["hours"] == 8      # one 32-minute-late night does not move it
    assert peak["windows"] == [["07:30", "23:30"]] and peak["hours"] == 16
    assert cheap["last_began"] == at(29, 23, 32).isoformat() and peak["last_began"] == at(30, 7, 33).isoformat()
    assert b["known_slots"] == 48 and b["last_change"] == at(30, 12, 4).isoformat()


def test_three_levels_and_a_window_each_side_of_midnight():
    s = []
    for d in range(20, 30):
        s += [(at(d, 0), 0.10), (at(d, 7), 0.25), (at(d, 16), 0.40), (at(d, 19), 0.25), (at(d, 22), 0.10)]
    b = bands(s, at(30, 6), LON)
    assert [lv["price"] for lv in b["levels"]] == [0.10, 0.25, 0.40]
    assert b["levels"][0]["windows"] == [["22:00", "07:00"]]
    assert b["levels"][1]["windows"] == [["07:00", "16:00"], ["19:00", "22:00"]]
    assert b["levels"][2]["windows"] == [["16:00", "19:00"]] and b["levels"][2]["hours"] == 3


def test_market_price_single_rate_and_too_little():
    agile = [(at(29, 0) + timedelta(minutes=30 * i), round(0.10 + 0.01 * (i % 20), 2)) for i in range(48)]
    v = bands(agile, at(30, 0, 1), LON)
    assert v["varies"] and v["levels"] == []
    flat = bands([(at(20, 0), 0.245)], at(30, 12), LON)
    assert flat["levels"] == [{"price": 0.245, "windows": [["00:00", "00:00"]], "hours": 24.0, "last_began": at(20, 0).isoformat()}]
    assert bands([], at(30, 12), LON) is None and bands([(at(30, 1), None)], at(30, 12), LON) is None
    assert bands([(at(30, 9), 0.2)], at(30, 12), LON) is None                 # three hours seen: too little
    part = bands([(at(30, 0), 0.2)], at(30, 14), LON)                        # half a day seen: the rest is not known yet
    assert part["known_slots"] == 28 and part["levels"][0]["windows"] == [["00:00", "14:00"]]


def test_a_new_price_takes_over_after_a_few_days_and_utc_input():
    s = [(datetime(2026, 11, 20, 0, tzinfo=UTC), 0.30), (datetime(2026, 11, 28, 0, tzinfo=UTC), 0.32)]   # a price rise
    b = bands(s, datetime(2026, 11, 30, 12, tzinfo=UTC), LON)
    assert [lv["price"] for lv in b["levels"]] == [0.32]
    b = bands(s, datetime(2026, 11, 28, 18, tzinfo=UTC), LON)                # the day of the rise: the older price still wins
    assert [lv["price"] for lv in b["levels"]] == [0.30] and b["levels"][0]["last_began"] == s[0][0].isoformat()


def test_windows_helper():
    slots = [0.1] * 10 + [0.2] * 38
    assert _windows(slots, 0.1) == [["00:00", "05:00"]] and _windows(slots, 0.2) == [["05:00", "00:00"]]
    assert _windows([None] * 4 + [0.1] * 44, 0.1) == [["02:00", "00:00"]]
