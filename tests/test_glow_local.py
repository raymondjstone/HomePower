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


def test_grid_energy_from_the_meters_own_counters_while_the_feed_is_live():
    from types import SimpleNamespace
    from core.energy import EnergyMeter
    from core.glow import counters
    from hp.coord_accounting import AccountingMixin

    def m(imp, exp):
        return json.dumps({"electricitymeter": {"energy": {"import": {"cumulative": imp}, "export": {"cumulative": exp}},
                                                "power": {"value": 0.5, "units": "kW"}}})
    assert counters(m(6613.405, 12.5)) == (6613.405, 12.5) and counters(msg(1)) is None     # no export counter: none
    g = GlowLocal()
    c = SimpleNamespace(meter=EnergyMeter({"grid_in": 100.0, "grid_out": 5.0}), glow_local=g)
    step = lambda gi, go: AccountingMixin._grid_from_glow(c, gi, go)
    g.on_message("glow/a/SENSOR/electricitymeter", m(6613.405, 12.5))
    c.meter.totals["grid_in"] += 0.01                           # (what the power added this step)
    assert step(0.01, 0.0) == (0.0, 0.0) and c.meter.get("grid_in") == 100.0   # the first counts: a starting point, power not added
    g.on_message("glow/a/SENSOR/electricitymeter", m(6613.905, 12.6))
    c.meter.totals["grid_in"] += 0.02
    gi, go = step(0.02, 0.0)
    assert round(gi, 3) == 0.5 and round(go, 3) == 0.1 and round(c.meter.get("grid_in"), 3) == 100.5 and round(c.meter.get("grid_out"), 3) == 5.1
    # a misread low export count (0) and back: nothing added (it was the whole counter again); a real reset after a while is
    for _ in range(2):
        g.on_message("glow/a/SENSOR/electricitymeter", m(6613.905, 0.0))
        assert step(0.0, 0.0) == (0.0, 0.0)
        g.on_message("glow/a/SENSOR/electricitymeter", m(6613.905, 12.6))
        assert step(0.0, 0.0) == (0.0, 0.0) and round(c.meter.get("grid_out"), 3) == 5.1
    g.on_message("glow/a/SENSOR/electricitymeter", m(6613.905, 0.2))
    assert step(0.0, 0.0) == (0.0, 0.0)
    c._glow_dips = {k: (t - 601, low) for k, (t, low) in c._glow_dips.items()}
    g.on_message("glow/a/SENSOR/electricitymeter", m(6613.905, 0.3))
    gi, go = step(0.0, 0.0)
    assert gi == 0.0 and round(go, 3) == 0.1 and round(c.meter.get("grid_out"), 3) == 5.2      # from the reset's first count
    c.meter.totals["grid_out"] = 5.1; c.meter.totals["mcount:glow:export"] = 12.6
    # the feed goes quiet: the power counts again, and the counters start afresh when it is back (nothing counted twice)
    g.at -= 120
    c.meter.totals["grid_in"] += 0.3
    assert step(0.3, 0.0) == (0.3, 0.0) and "mcount:glow:import" not in c.meter.totals
    g.on_message("glow/a/SENSOR/electricitymeter", m(6620.0, 12.6))
    assert step(0.0, 0.0) == (0.0, 0.0) and round(c.meter.get("grid_in"), 3) == 100.8
    # after a restart: the last counts kept cover the time Home Assistant was stopped...
    g2 = GlowLocal()
    c2 = SimpleNamespace(meter=EnergyMeter({"grid_in": 10.0, "grid_out": 0.0, "mcount:glow:import": 6620.0, "mcount:glow:export": 12.6}), glow_local=g2)
    g2.on_message("glow/a/SENSOR/electricitymeter", m(6622.0, 12.6))
    assert AccountingMixin._grid_from_glow(c2, 0.0, 0.0) == (2.0, 0.0)
    # ...but not when the power was counted first, while the feed had not started yet: that time would count twice
    g3 = GlowLocal()
    c3 = SimpleNamespace(meter=EnergyMeter({"grid_in": 10.3, "grid_out": 0.0, "mcount:glow:import": 6620.0, "mcount:glow:export": 12.6}), glow_local=g3)
    assert AccountingMixin._grid_from_glow(c3, 0.3, 0.0) == (0.3, 0.0)         # feed not started: the power counted
    g3.on_message("glow/a/SENSOR/electricitymeter", m(6622.0, 12.6))
    assert AccountingMixin._grid_from_glow(c3, 0.0, 0.0) == (0.0, 0.0) and c3.meter.get("grid_in") == 10.3


def test_a_second_display_on_the_broker_does_not_take_over_while_the_first_sends():
    """#330: two displays (two supplies) on one broker: the grid reading stays with the one followed, rather than flipping
    between two meters every few seconds; once it stops sending, the other is followed."""
    g = GlowLocal()
    g.on_message("glow/one/SENSOR/electricitymeter", msg(1.0), now=100.0)
    g.on_message("glow/two/SENSOR/electricitymeter", msg(-3.0), now=101.0)
    g.on_message("glow/two/SENSOR/electricitymeter", msg(-3.0), now=102.0)
    assert g.reading(102.0) == (1000.0, 2.0) and g.device == "one" and g.others == {"two"}
    g.on_message("glow/one/SENSOR/electricitymeter", msg(1.2), now=110.0)
    assert g.reading(110.0) == (1200.0, 0.0)
    g.on_message("glow/two/SENSOR/electricitymeter", msg(-3.0), now=110.0 + FRESH_S + 1)     # the first has gone quiet
    assert g.device == "two" and g.reading(110.0 + FRESH_S + 1) == (-3000.0, 0.0)
