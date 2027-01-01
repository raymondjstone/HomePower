import pytest
from datetime import datetime, time, timedelta, timezone

from core.meter import MeterReader
from core.rates import infer_offpeak

UTC = timezone.utc


def test_power_units():
    m = MeterReader()
    assert m.read("g", "1.5", "kW", 0) == 1500
    assert m.read("g", "800", "W", 0) == 800
    assert m.read("g", "800", None, 0) == 800
    assert m.read("g", "unavailable", "W", 0) is None


def test_milli_units_are_not_read_as_mega():
    from core.billcheck import kwh_from
    from core.meter import unit_key
    m = MeterReader()
    assert m.read("p", "2500", "mW", 0) == 2.5 and m.read("p", "0.002", "MW", 0) == 2000     # a milliwatt plug, a megawatt
    assert m.read("c", "1000000", "mWh", 0) is None and round(m.read("c", "1000010", "mWh", 36)) == 1   # 10 mWh in 36 s: 1 W
    assert unit_key(" kW ") == "kw" and unit_key("MWh") == "mwh" and unit_key(None) == ""
    assert kwh_from("5000", "mWh") == 0.005 and kwh_from("2", "MWh") == 2000


def test_energy_counter_becomes_power():
    m = MeterReader()
    assert m.read("g", "100.000", "kWh", 0) is None          # first sight
    w = m.read("g", "100.010", "kWh", 30)                    # 10 Wh in 30 s = 1200 W
    assert round(w) == 1200
    assert round(m.read("g", "100.010", "kWh", 50)) == 1200   # held between counter updates
    assert m.read("g", "100.010", "kWh", 200) == 0.0          # still for >2 steps: no power
    assert m.read("g", "5.0", "kWh", 230) is None             # lower: no reading until the count tells why...
    assert m.read("g", "5.0", "kWh", 240) is None
    assert round(m.read("g", "5.005", "kWh", 260)) == 600     # ...rising from it: a reset (a daily counter), counted from it
    # a misread 0 and back (the same 0 read for a while): never the whole counter in that time (it read megawatts)
    assert m.read("g", "0", "kWh", 270) is None and m.read("g", "0", "kWh", 280) is None
    assert round(m.read("g", "5.010", "kWh", 290)) == 600     # 5 Wh in the 30 s since 260 (the dip skipped)
    # lower and not moving for 10 minutes: a reset all the same (no power until it moves)
    assert m.read("g", "1.0", "kWh", 300) is None and m.read("g", "1.0", "kWh", 900) is None
    assert m.read("g", "1.0", "kWh", 1201) == 0.0
    assert round(m.read("g", "1.01", "kWh", 1231)) == 39       # (10 Wh since it was first seen there, at 300)
    # a counter that never moves after it is first seen (a solar counter at night, after a restart): unknown at first,
    # then no power once it has been still a full window, never "no reading" all night
    n = MeterReader()
    assert n.read("pv", "812.4", "kWh", 0) is None and n.read("pv", "812.4", "kWh", 600) is None
    assert n.read("pv", "812.4", "kWh", 901) == 0.0


def _go(days=7, tz=UTC):
    """Octopus-Go-like: 7p from 00:30 to 05:30, 30p otherwise."""
    start = datetime(2026, 11, 1, 0, 0, tzinfo=tz)
    out = []
    for d in range(days):
        day = start + timedelta(days=d)
        out += [(day + timedelta(minutes=30), 7.0), (day + timedelta(hours=5, minutes=30), 30.0)]
    return [(start, 30.0)] + out, start + timedelta(days=days)


def test_infer_night_window():
    s, until = _go()
    t = infer_offpeak(s, until)
    assert t and t.start == time(0, 30) and t.end == time(5, 30)
    assert t.offpeak == 7.0 and t.peak == 30.0


def test_infer_night_window_from_a_sensor_that_changes_seconds_late():
    """#1343: read at each half-hour's first moment the old price still stood, and the window came out half an hour late."""
    s, until = _go()
    for late in (timedelta(seconds=1), timedelta(seconds=50), timedelta(minutes=14)):
        t = infer_offpeak([(a + late, p) for a, p in s], until)
        assert t and (t.start, t.end, t.offpeak, t.peak) == (time(0, 30), time(5, 30), 7.0, 30.0)
    t = infer_offpeak([(a - timedelta(seconds=5), p) for a, p in s], until)          # (or a clock a little fast)
    assert t and (t.start, t.end) == (time(0, 30), time(5, 30))


def test_infer_window_across_midnight():
    start = datetime(2026, 11, 1, tzinfo=UTC)
    s = [(start, 30.0)]
    for d in range(5):
        day = start + timedelta(days=d)
        s += [(day + timedelta(hours=23, minutes=30), 8.0), (day + timedelta(days=1, hours=5, minutes=30), 30.0)]
    t = infer_offpeak(s, start + timedelta(days=5))
    assert t.start == time(23, 30) and t.end == time(5, 30)


def test_infer_rejects_flat_short_and_dynamic():
    start = datetime(2026, 11, 1, tzinfo=UTC)
    assert infer_offpeak([(start, 30.0), (start + timedelta(hours=3), 30.0)], start + timedelta(days=3)) is None   # flat
    s, until = _go(days=1)
    assert infer_offpeak(s, start + timedelta(hours=10)) is None                                                    # too short
    import random
    rng = random.Random(1)
    dyn = [(start + timedelta(minutes=30 * i), rng.uniform(5, 40)) for i in range(48 * 5)]
    assert infer_offpeak(dyn, start + timedelta(days=5)) is None                                                    # scattered


def test_an_energy_in_any_unit_home_assistant_offers():
    """#940: a counter shown in MJ was read as watts, a forecast in MWh as kWh."""
    from core.billcheck import kwh_from
    from core.meter import in_kwh
    for unit, v in (("Wh", 20000), ("kWh", 20), ("MWh", 0.02), ("GWh", 2e-5), ("J", 72e6), ("kJ", 72000), ("MJ", 72), ("GJ", 0.072), ("TWh", 2e-8), ("cal", 72e6 / 4.184),
                    ("kcal", 72e3 / 4.184), ("Mcal", 72 / 4.184), ("Gcal", 0.072 / 4.184), ("thm", 20 / 29.307107), (None, 20), ("", 20)):
        assert abs(in_kwh(v, unit) - 20) < 1e-9 and abs(kwh_from(v, unit) - 20) < 1e-9, unit
    assert kwh_from(5, "m³") is None and in_kwh(5, "m³") == 5
    m = MeterReader()
    for unit, v in (("W", 1500), ("kW", 1.5), ("MW", 0.0015), ("GW", 1.5e-6), ("TW", 1.5e-9), ("mW", 1.5e6), ("BTU/h", 5118.2125)):
        assert abs(m.read("p", str(v), unit, 0) - 1500) < 1e-3, unit         # (#1025)
    m.read("g", "3600", "MJ", 0)
    assert abs(m.read("g", "3603.6", "MJ", 3600) - 1000) < 1e-6          # 1 kWh in an hour


def test_the_page_and_the_readers_know_the_same_units():
    """#1025: the unit table of the panel (panel-util.js) is the one of core/meter.py, and a battery's entities are read by it."""
    import re
    from pathlib import Path
    from types import SimpleNamespace

    from core.meter import _ENERGY_KWH, POWER_W, unit_key
    from hp.adapters.ha_entities import HaEntityAdapter
    js = (Path(__file__).parents[1] / "custom_components/homepower/frontend/panel-util.js").read_text(encoding="utf8")
    block = js[js.index("const UNITS"):js.index("const SERIES")]
    for name, table in (("power", POWER_W), ("energy", _ENERGY_KWH)):
        rows = [x.split(":") for x in re.search(name + r": \{([^}]*)\}", block)[1].split(",")]
        assert {unit_key(u.strip().strip('"')): eval(v) for u, v in rows} == pytest.approx(table), name       # noqa: S307 - plain arithmetic of our own file

    class Ent(HaEntityAdapter):
        def __init__(self, unit):
            self.ent = {"set_power": "number.p"}
            self.hass = SimpleNamespace(states=SimpleNamespace(get=lambda _e: SimpleNamespace(attributes={"unit_of_measurement": unit})))
    assert [Ent(u)._scale("set_power") for u in ("W", "kW", "MW", "mW", None)] == [1.0, 1000.0, 1e6, 0.001, 1.0]
