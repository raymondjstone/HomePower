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
