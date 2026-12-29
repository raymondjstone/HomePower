"""The IHD tab's rules for a Hildebrand Glow account's data (core/ihd.py): units, the half-hour windows, which day's totals,
tariffs, and the display's MQTT messages (zeros, dips and the daily reset left out as the Glow integration did)."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace as NS

from core import ihd

UTC = timezone.utc


def local(d):
    return d          # the tests' times are already "local"


def test_units_and_windows():
    assert ihd.unit_key(" kWh ") == "kwh" and ihd.unit_key(None) == ""
    assert ihd.should_update(datetime(2026, 1, 1, 10, 5)) and ihd.should_update(datetime(2026, 1, 1, 10, 33))
    assert not ihd.should_update(datetime(2026, 1, 1, 10, 6)) and not ihd.should_update(datetime(2026, 1, 1, 10, 36))
    assert ihd.current_window(datetime(2026, 1, 1, 10, 31)) == (date(2026, 1, 1), 10, 1)
    assert ihd.current_window(datetime(2026, 1, 1, 10, 20)) is None
    assert ihd.valid_prefix("glow") and ihd.valid_prefix("home/glow") and not ihd.valid_prefix("a+b") and not ihd.valid_prefix("a#")
    assert ihd.valid_prefix("my glow") and not ihd.valid_prefix("a\x00b")         # a space is allowed in a topic, as by the Glow integration
    assert not ihd.valid_prefix("/x") and not ihd.valid_prefix("")
    assert ihd.scaled(None, 1, 2) is None and ihd.scaled("x", 1, 2) is None and ihd.scaled(1234, 100, 2) == 12.34


def test_day_span():
    sod = lambda d: d.replace(hour=0, minute=0, second=0, microsecond=0)
    early = datetime(2026, 3, 2, 1, 5)
    assert ihd.day_span(early, sod) == (datetime(2026, 3, 1), datetime(2026, 3, 1, 23, 59, 59))     # yesterday's, whole
    later = datetime(2026, 3, 2, 14, 7, 31, 5)
    assert ihd.day_span(later, sod) == (datetime(2026, 3, 2), datetime(2026, 3, 2, 14, 7))


def test_current_tariff():
    now = datetime(2026, 5, 1, tzinfo=UTC)
    e = lambda n, d: NS(name=n, effective_from=d)
    assert ihd.current_tariff([], now) is None
    hist = [e("old", datetime(2025, 1, 1, tzinfo=UTC)), e("now", None), e("next", datetime(2027, 1, 1, tzinfo=UTC))]
    assert ihd.current_tariff(hist, now).name == "now"
    future = [e("a", datetime(2027, 1, 1, tzinfo=UTC)), e("b", datetime(2028, 1, 1, tzinfo=UTC))]
    assert ihd.current_tariff(future, now).name == "b"                 # all later: the newest


def body(power=0.951, pu="kW", cum=6613.405, day=13.252, iu="kWh", export=1.5, rate=0.05, standing=0.24, **kw):
    b = {"timestamp": "2026-06-11T20:38:00Z", "energy": {"export": {"cumulative": export, "units": "kWh"},
         "import": {"cumulative": cum, "day": day, "units": iu, "mpan": "1", "supplier": "ABC",
                    "price": {"unitrate": rate, "standingcharge": standing}}}, "power": {"value": power, "units": pu}}
    b.update(kw)
    return b


def test_parse_payload():
    at = datetime(2026, 6, 11, 20, 38, 5, tzinfo=UTC)
    d = ihd.parse_meter_payload(body(), at)
    assert d.power == 0.951 and d.import_cumulative == 6613.405 and d.import_day == 13.252 and d.export_cumulative == 1.5
    assert d.unit_rate == 0.05 and d.standing_charge == 0.24 and d.supplier == "ABC" and d.timestamp.tzinfo is not None
    w = ihd.parse_meter_payload(body(power=951, pu="W", cum=6613405, day=13252, iu="Wh"), at)
    assert round(w.power, 3) == 0.951 and round(w.import_cumulative, 3) == 6613.405 and round(w.import_day, 3) == 13.252
    assert ihd.parse_meter_payload(body(power=-8388.608), at).power is None            # the display's "no reading"
    assert ihd.parse_meter_payload(body(power=True, timestamp="nonsense"), at).power is None
    assert ihd.parse_meter_payload(body(timestamp="2026-06-11T20:38:00"), at).timestamp.tzinfo == UTC
    assert ihd.parse_meter_payload(body(timestamp=5), at).timestamp is None
    assert ihd.parse_meter_payload({"energy": {"import": {"supplier": 7}}, "power": {"value": "nan"}}, at).supplier is None
    gas = ihd.parse_meter_payload({"energy": {"import": {"cumulativevol": 100, "cumulativevolunits": "ft3"}}}, at)
    assert round(gas.volume_cumulative, 3) == 2.832
    assert ihd.parse_meter_payload({"energy": "x", "power": None}, at).import_day is None


def test_merge_zeros_dips_and_prices():
    t0 = datetime(2026, 6, 11, 12, 0)
    first = ihd.merge_meter_data(None, ihd.parse_meter_payload(body(cum=0, rate=0, standing=0, export=0), t0), local)
    assert first.import_cumulative is None and first.unit_rate is None and first.standing_charge is None and first.export_cumulative is None
    a = ihd.merge_meter_data(None, ihd.parse_meter_payload(body(), t0), local)
    dip = ihd.parse_meter_payload(body(cum=6000, power=None, rate=0, standing=0, export=0, timestamp=None), t0 + timedelta(seconds=10))
    dip.supplier = None
    b = ihd.merge_meter_data(a, dip, local)
    assert b.import_cumulative == 6613.405 and b.power is None and b.unit_rate == 0.05 and b.supplier == "ABC"
    assert b.timestamp == a.timestamp and b.export_cumulative == 1.5
    up = ihd.merge_meter_data(b, ihd.parse_meter_payload(body(cum=6614, rate=0.06), t0 + timedelta(seconds=20)), local)
    assert up.import_cumulative == 6614 and up.unit_rate == 0.06
    no_day = ihd.parse_meter_payload({"energy": {"import": {}}}, t0 + timedelta(seconds=30))
    assert ihd.merge_meter_data(up, no_day, local).import_day == up.import_day


def test_a_meter_exchanged_is_read_on_after_an_hour():
    """A register lower for good is another meter's; a dip, however often, is not (#1076)."""
    t0 = datetime(2026, 6, 11, 12, 0)
    msg = lambda cum, mins: ihd.parse_meter_payload(body(cum=cum), t0 + timedelta(minutes=mins))
    d = ihd.merge_meter_data(None, msg(6613.0, 0), local)
    for i in range(1, 180):                                           # three hours with a dip every second message
        d = ihd.merge_meter_data(d, msg(0.2 if i % 2 else 6613.0 + i / 100, i), local)
        assert d.import_cumulative >= 6613.0
    d = ihd.merge_meter_data(d, msg(6620.0, 180), local)
    for i, cum in ((181, 1.0), (200, 0), (240, 1.5), (241, 1.6), (242, 1.7)):       # (a 0 among them says nothing)
        kept = d
        d = ihd.merge_meter_data(d, msg(cum, i), local)
        assert d.import_cumulative == (6620.0 if i < 241 else cum), i
    assert kept.lower_since == {} and d.lower_since == {}
    assert ihd.merge_meter_data(d, msg(1.0, 243), local).import_cumulative == 1.7          # and dips of the new one are left out


def test_day_total_reset_rules():
    m = lambda day, at: ihd.parse_meter_payload(body(day=day), at)
    evening = datetime(2026, 6, 11, 23, 59)
    d = ihd.merge_meter_data(None, m(20.0, evening), local)
    d = ihd.merge_meter_data(d, m(19.0, evening + timedelta(seconds=10)), local)
    assert d.import_day == 20.0                                       # a fall in the evening: a glitch
    d = ihd.merge_meter_data(d, m(0.1, datetime(2026, 6, 12, 0, 1)), local)
    assert d.import_day == 0.1 and d.day_reset_on == date(2026, 6, 12) and d.day_before_reset == 20.0
    d = ihd.merge_meter_data(d, m(20.0, datetime(2026, 6, 12, 0, 2)), local)
    assert d.import_day == 0.1                                        # yesterday's again just after: held low
    d = ihd.merge_meter_data(d, m(0.05, datetime(2026, 6, 12, 0, 3)), local)
    assert d.import_day == 0.1                                        # a second fall the same day: left out
    d = ihd.merge_meter_data(d, m(0.3, datetime(2026, 6, 12, 0, 4)), local)
    assert d.import_day == 0.3
    d = ihd.merge_meter_data(d, m(25.0, datetime(2026, 6, 12, 3, 0)), local)
    assert d.import_day == 25.0                                       # past the grace: a rise is a rise
    quiet = ihd.merge_meter_data(d, m(4.0, datetime(2026, 6, 13, 9, 0)), local)
    assert quiet.import_day == 4.0 and quiet.day_reset_on == date(2026, 6, 13)     # the feed was quiet over midnight
    none_yet = ihd.merge_meter_data(None, ihd.parse_meter_payload({"energy": {"import": {}}}, evening), local)
    assert ihd.merge_meter_data(none_yet, m(3.0, evening), local).import_day == 3.0


def test_route():
    e1, e2, g = NS(supply="electricity", mpxn="1"), NS(supply="electricity", mpxn="2"), NS(supply="gas", mpxn=None)
    assert ihd.mqtt_route([e1, e2, g], "electricitymeter", "2") is e2
    assert ihd.mqtt_route([e1, e2, g], "electricitymeter", "9") is None              # two, neither matches
    assert ihd.mqtt_route([e1, g], "electricitymeter", "9") is e1                    # the one there is
    assert ihd.mqtt_route([e1, g], "gasmeter", None) is g


def test_todays_usage_never_falls_once_the_day_has_settled():
    """#793: the DCC's total, behind the display's, does not pull it down; yesterday's total just after midnight does not stay."""
    def at(d, h, m=0):
        return datetime(2026, 12, d, h, m)
    assert ihd.day_total_shown(24.473, at(24, 8, 18), (at(24, 8, 13), 26.271)) == 26.271
    assert ihd.day_total_shown(26.272, at(24, 8, 23), (at(24, 8, 18), 26.271)) == 26.272
    assert ihd.day_total_shown(24.473, at(24, 8, 18), None) == 24.473
    # midnight as it was: yesterday's total goes on for a while, then the day's own
    shown, seen = None, []
    for h, m, value in ((0, 0, 31.309), (0, 1, 31.309), (0, 2, 0.05), (1, 59, 9.9), (2, 0, 10.0), (2, 1, 9.5), (8, 0, 26.0), (8, 1, 24.0)):
        now = at(24, h, m)
        shown = (now, ihd.day_total_shown(value, now, shown))
        seen.append(shown[1])
    assert seen == [31.309, 31.309, 0.05, 9.9, 10.0, 10.0, 26.0, 26.0]
    assert ihd.day_total_shown(0.1, at(25, 3), shown) == 0.1              # another day's


def test_a_display_quiet_from_just_after_midnight_still_starts_the_new_day():
    """#793: it had sent yesterday's total once more, and was next heard after 02:00."""
    def msg(h, m, kwh):
        return ihd.MqttMeterData(received=datetime(2026, 12, 24, h, m), import_day=kwh)
    q = ihd.merge_meter_data(msg(0, 1, 31.3), msg(3, 0, 12.0), local)
    assert q.import_day == 12.0 and q.day_reset_on == date(2026, 12, 24)
    assert ihd.merge_meter_data(q, msg(3, 1, 5.0), local).import_day == 12.0          # after that a dip is a glitch again
    seen = ihd.merge_meter_data(ihd.merge_meter_data(msg(0, 1, 31.3), msg(0, 5, 0.1), local), msg(1, 50, 9.0), local)
    assert ihd.merge_meter_data(seen, msg(2, 1, 0.0), local).import_day == 9.0        # the day had begun: a dip
