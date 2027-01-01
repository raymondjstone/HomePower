"""Energy counters read as power and as energy (core/meter.py)."""


def test_a_counter_gives_its_own_energy():
    """#847: the energy is what the counter went up by, not its power added up again."""
    from core.energy import EnergyMeter
    from core.meter import MeterReader

    r, m, now, count, used = MeterReader(25_000.0), EnergyMeter(), 0.0, 5.0, 0.0
    for watts, minutes in ((3000, 20), (0, 60), (80, 600), (2000, 3), (0, 40)) * 4:
        for _ in range(minutes * 6):
            now, count, used = now + 10, count + watts / 360_000, used + watts / 360_000
            r.read("k", f"{count:.2f}", "kWh", now)
            up = r.take_kwh("k")
            assert up is not None
            m.count("x", up)
    assert abs(m.get("x_in") - used) < 0.02 and r.take_kwh("k") == 0.0
    r.read("k", f"{count + 0.05:.2f}", "kWh", now + 5)
    r.take_kwh("k")
    r.read("k", f"{count + 5:.2f}", "kWh", now + 10)                # 5 kWh in ten seconds: a misread
    assert r.take_kwh("k") == 0.0
    r.read("k", "0.5", "kWh", now + 20)
    r.read("k", "0.6", "kWh", now + 620)                            # reset, and counting on from there
    up = r.take_kwh("k")
    assert up is not None and abs(up - 0.1) < 1e-9
    r.read("k", "900", "W", now + 630)
    assert r.take_kwh("k") is None and r.take_kwh("other") is None  # (a power sensor)


def test_a_counter_gone_for_a_moment_goes_on_from_its_count():
    """#1307: what it counted meanwhile is known; gone for longer, or counted from elsewhere meanwhile, it starts afresh."""
    from core.meter import MeterReader

    for gone_s, other, up in ((10, False, 0.2), (300, False, 0.2), (301, False, 0.0), (10, True, 0.0)):
        for state in ("unavailable", "nan", None):
            r = MeterReader()
            r.read("k", "5.0", "kWh", 0.0)
            r.read("k", "5.1", "kWh", 100.0)
            assert abs((r.take_kwh("k") or 0.0) - 0.1) < 1e-9
            r.elsewhere("k", "never seen")                                  # (it has its reading: nothing to start afresh)
            for t in range(200, 200 + gone_s + 1, 10):
                assert r.read("k", state, None, float(t)) is None and r.take_kwh("k") is None
            if other:
                r.elsewhere("k")
            w = r.read("k", "5.3", "kWh", 200.0 + gone_s)
            assert abs((r.take_kwh("k") or 0.0) - up) < 1e-9, (gone_s, other, state)
            assert (w is None) is (up == 0.0) and (up == 0.0 or abs(w - 0.2 * 3.6e6 / (100 + gone_s)) < 1e-6)
    r = MeterReader()
    r.read("k", "5.0", "kWh", 0.0)
    for t in (100.0, 500.0, 600.0):                                          # each time it goes, the time starts again
        r.read("k", "unavailable", None, t)
        r.read("k", "5.0", "kWh", t + 50)
    r.read("k", "5.2", "kWh", 700.0)
    assert abs((r.take_kwh("k") or 0.0) - 0.2) < 1e-9
