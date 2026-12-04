"""Charging a cold battery gently, or not at all (core/cold.py)."""
from core.cold import cold_limit
from core.models import Actual, Capabilities, Desired, Mode

CAPS = Capabilities(capacity_wh=10000, max_charge_w=3000, max_discharge_w=3000)
CH = Desired(Mode.CHARGE, 2000, 90)


def test_cold_stops_or_halves_charging():
    want, note = cold_limit(CH, Actual(online=True, temp_c=-2), CAPS)
    assert want == Desired(Mode.HOLD) and "too cold" in note
    want, note = cold_limit(CH, Actual(online=True, temp_c=3), CAPS)
    assert want == Desired(Mode.CHARGE, 1000, 90) and "half power" in note
    assert cold_limit(CH, Actual(online=True, temp_c=15), CAPS) == (CH, "")
    assert cold_limit(CH, Actual(online=True, temp_c=0.0), CAPS) == (CH, "")      # 0.0 exactly: not reported


def test_the_battery_s_own_limit():
    want, note = cold_limit(CH, Actual(online=True, temp_c=20, avail_charge_w=1200), CAPS)
    assert want.power_w == 1200 and "1200 W" in note
    want, note = cold_limit(CH, Actual(online=True, temp_c=3, avail_charge_w=600), CAPS)
    assert want.power_w == 600 and "half power" in note
    assert cold_limit(CH, Actual(online=True, avail_charge_w=0), CAPS) == (CH, "")      # 0 = not known


def test_left_alone():
    assert cold_limit(Desired(Mode.DISCHARGE, 500), Actual(online=True, temp_c=-5), CAPS)[1] == ""
    assert cold_limit(CH, Actual(online=False, temp_c=-5), CAPS)[1] == ""
    no_hold = Capabilities(capacity_wh=1, max_charge_w=1, max_discharge_w=1, supported_modes=frozenset({Mode.AUTO, Mode.CHARGE}))
    assert cold_limit(CH, Actual(online=True, temp_c=-5), no_hold)[0].power_w == 1000    # cannot hold: halved instead
    cloud = Capabilities(capacity_wh=1, max_charge_w=1, max_discharge_w=1, power_control=False)
    assert cold_limit(CH, Actual(online=True, temp_c=3), cloud) == (CH, "")                # picks its own rate
    assert cold_limit(Desired(Mode.CHARGE), Actual(online=True, temp_c=3), CAPS)[1] == ""


def test_zero_degrees_from_a_battery_s_packs_is_a_real_reading():
    from core.models import Pack
    packs = (Pack(1, temp_min_c=0.0, temp_max_c=3.0),)
    want, note = cold_limit(CH, Actual(online=True, temp_c=0.0, packs=packs), CAPS)
    assert want.power_w == CH.power_w // 2 and "cold (0 °C)" in note
    assert cold_limit(CH, Actual(online=True, temp_c=0.0), CAPS)[0] == CH        # a register answering 0: no reading
