"""A Glow display's local MQTT readings (core/glow.py, glow_local.py)."""
import json
from datetime import datetime, timedelta, timezone

from core.glow import ERROR_KW, TOPIC, device_of, parse, sent_at
from hp.glow_local import FRESH_S, GlowLocal


def msg(kw, units="kW", at=None):
    at = at or datetime.now(timezone.utc)
    return json.dumps({"electricitymeter": {"timestamp": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "energy": {"import": {"cumulative": 6613.405}},
                                            "power": {"value": kw, "units": units}}})


def test_parse_the_displays_message():
    assert parse(msg(0.951)) == 951.0                            # importing
    assert parse(msg(-1.2)) == -1200.0                           # exporting: the meter's demand is signed
    assert parse(msg(ERROR_KW)) is None                          # the meter's "no reading"
    assert parse(msg(0.5, "W")) == 0.5 and parse(msg(2, "MW")) is None   # units; a misread (2 MW) is no reading
    for junk in ("", "nonsense", "{}", json.dumps({"electricitymeter": {}}), json.dumps({"gasmeter": {"power": {"value": 1}}}),
                 msg("abc"), msg(float("nan")), None, b"\xff"):
        assert parse(junk) is None, junk
    assert parse(msg(0.3).encode()) == 300.0                     # bytes, as MQTT hands them over
    assert device_of("glow/AABBCCDDEEFF/SENSOR/electricitymeter") == "AABBCCDDEEFF"
    assert device_of("home/x/SENSOR/electricitymeter") == "x" and device_of("glow/x/SENSOR/gasmeter") is None
    assert TOPIC == "+/+/SENSOR/electricitymeter"


def test_only_an_up_to_date_reading_is_used():
    g = GlowLocal()
    assert g.reading(100.0) is None
    g.on_message("glow/abc/SENSOR/electricitymeter", msg(1.5), now=100.0)
    assert g.reading(105.0) == (1500.0, 5.0) and g.device == "abc"
    g.on_message("glow/abc/SENSOR/electricitymeter", "garbage", now=110.0)        # a bad message keeps the last good one
    assert g.reading(110.0) == (1500.0, 10.0) and g.messages == 2
    assert g.reading(100.0 + FRESH_S + 1) is None                                  # gone quiet: no longer the grid now


def test_an_old_message_is_not_the_grid_now():
    """A broker hands over its retained copy of the last message on subscribing, however old: its own timestamp says so."""
    g = GlowLocal()
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    g.on_message("glow/a/SENSOR/electricitymeter", msg(2.0, at=now - timedelta(hours=3)), now=100.0, utc_now=now)
    assert g.reading(100.0) is None and g.messages == 1
    g.on_message("glow/a/SENSOR/electricitymeter", msg(0.4, at=now - timedelta(seconds=8)), now=101.0, utc_now=now)
    assert g.reading(101.0) == (400.0, 0.0)
    no_stamp = json.dumps({"electricitymeter": {"power": {"value": 0.5, "units": "kW"}}})        # says nothing: used
    g.on_message("glow/a/SENSOR/electricitymeter", no_stamp, now=102.0, utc_now=now)
    assert g.reading(102.0) == (500.0, 0.0)
    assert sent_at(msg(1, at=now)) == now and sent_at("junk") is None and sent_at(json.dumps({"electricitymeter": {"timestamp": "x"}})) is None
