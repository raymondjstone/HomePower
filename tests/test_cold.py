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
    assert cold_limit(CH, Actual(online=True, temp_c=-5), no_hold)[0].mode is Mode.HOLD    # the engine leaves it to its own control (#993)
    only = Capabilities(capacity_wh=1, max_charge_w=1, max_discharge_w=1, supported_modes=frozenset({Mode.CHARGE}))
    assert cold_limit(CH, Actual(online=True, temp_c=-5), only)[0].power_w == 1000    # nothing else it can do: halved
    cloud = Capabilities(capacity_wh=1, max_charge_w=1, max_discharge_w=1, power_control=False)
    assert cold_limit(CH, Actual(online=True, temp_c=3), cloud) == (CH, "")                # picks its own rate


def test_zero_degrees_from_a_battery_s_packs_is_a_real_reading():
    from core.models import Pack
    packs = (Pack(1, temp_min_c=0.0, temp_max_c=3.0),)
    want, note = cold_limit(CH, Actual(online=True, temp_c=0.0, packs=packs), CAPS)
    assert want.power_w == CH.power_w // 2 and "cold (0 °C)" in note
    assert cold_limit(CH, Actual(online=True, temp_c=0.0), CAPS)[0] == CH        # a register answering 0: no reading


def test_a_charge_without_a_power_is_limited_too():
    """A charge schedule may leave its power out: the battery then charges flat out, so a cold one is still slowed down."""
    no_power = Desired(Mode.CHARGE, None, 90)
    want, note = cold_limit(no_power, Actual(online=True, temp_c=3), CAPS)
    assert want == Desired(Mode.CHARGE, 1500, 90) and "half power" in note
    want, note = cold_limit(no_power, Actual(online=True, temp_c=20, avail_charge_w=800), CAPS)
    assert want.power_w == 800 and "800 W" in note
    assert cold_limit(no_power, Actual(online=True, temp_c=20), CAPS) == (no_power, "")
    no_rate = Capabilities(capacity_wh=1, max_charge_w=0, max_discharge_w=1)
    assert cold_limit(no_power, Actual(online=True, temp_c=3), no_rate) == (no_power, "")


def test_a_battery_that_heats_itself_is_asked_for_full_power_in_the_cold():
    """Its own option (#689): the plan's power, not what it offers, half of it or a hold; and only while it is cold."""
    from datetime import datetime, timezone
    from core.engine import DevIn, Settings, World, compute
    from core.models import DeviceConfig, Pack
    from core.schedule import ScheduleEntry
    from datetime import time

    def ask(heats, caps=CAPS, **act):
        d = DevIn(DeviceConfig("a", "a", "x", caps, extra={}), Actual(online=True, soc=30.0, power_w=0.0, mode=Mode.AUTO, **act), heats=heats)
        sched = ScheduleEntry("s", frozenset(), time(0, 0), time(0, 0), Desired(Mode.CHARGE, 2000), all_day=True)
        res = compute(World(now=datetime(2026, 12, 1, 2, tzinfo=timezone.utc), devices=[d], settings=Settings(), schedules=[sched]))
        return res.wants["a"], res.reasons["a"], res.heating
    want, why, heating = ask(True, temp_c=4.0, avail_charge_w=300.0)
    assert want.power_w == 2000 and "heats itself" in why and heating == {"a"}
    assert ask(True, temp_c=-3.0)[0].mode is Mode.CHARGE and ask(True, temp_c=9.0, avail_charge_w=600.0)[0].power_w == 2000
    want, why, heating = ask(False, temp_c=4.0, avail_charge_w=300.0)
    assert want.power_w == 300 and not heating
    want, why, heating = ask(True, temp_c=20.0, avail_charge_w=300.0)        # not cold (nearly full, say): what it offers
    assert want.power_w == 300 and not heating
    assert ask(True, temp_c=0.0, avail_charge_w=300.0)[0].power_w == 300      # exactly 0.0: not reported
    assert ask(True, temp_c=0.0, avail_charge_w=300.0, packs=(Pack(1, temp_min_c=0.0),))[0].power_w == 2000
    no_hold = Capabilities(capacity_wh=10000, max_charge_w=3000, max_discharge_w=3000, supported_modes=frozenset({Mode.AUTO, Mode.CHARGE}))
    want, why, _ = ask(False, no_hold, temp_c=-3.0)                           # one that cannot hold (#993)
    assert want == Desired(Mode.AUTO) and "too cold to charge" in why and "its own control" in why
    assert ask(True, temp_c=9.0)[2] == set()                                  # nothing held it back: nothing to ask for


def test_asking_a_battery_to_heat_itself_is_given_up_when_it_does_nothing():
    from core.cold import HEAT_AGAIN_S, HEAT_TRY_S, HeatWatch
    w = HeatWatch()
    assert w.allowed("a", 0) and not w.watch("a", False, False, False, 0)
    assert not w.watch("a", True, False, False, 10) and not w.watch("a", True, False, True, 500)       # it charges, or heats
    assert not w.watch("a", True, False, False, 500 + HEAT_TRY_S - 1) and w.allowed("a", 500)
    assert w.watch("a", True, False, False, 500 + HEAT_TRY_S)
    t = 500 + HEAT_TRY_S
    assert not w.allowed("a", t + 1) and w.allowed("b", t + 1) and w.allowed("a", t + HEAT_AGAIN_S)
    assert w.watch("a", True, True, True, t + HEAT_AGAIN_S) and not w.allowed("a", t + HEAT_AGAIN_S + 1)      # refused: at once


def test_the_option_is_kept_for_an_anker_only():
    from core.serde import device_from_dict, device_to_dict
    raw = {"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "capacity_wh": 10000, "max_charge_w": 2500, "max_discharge_w": 2500,
           "connection": {"host": "192.0.2.1"}}
    assert device_to_dict(device_from_dict(raw))["self_heats"] is False
    on = device_to_dict(device_from_dict({**raw, "self_heats": True}))
    assert on["self_heats"] is True and device_to_dict(device_from_dict(on))["self_heats"] is True
    other = {**raw, "kind": "sessy", "self_heats": True, "connection": {"host": "192.0.2.1", "username": "u", "password": "p"}}
    assert device_to_dict(device_from_dict(other))["self_heats"] is False


def test_a_zero_after_a_reading_near_freezing_is_real():
    """Whole degrees pass through 0: charged at half power there, as at 1 °C (#994). A register with no value is still none."""
    from core.cold import ZeroSeen, heat_note
    z = ZeroSeen()
    assert not z.real("a", 0.0) and not z.real("a", None)           # nothing but 0 so far: no value
    assert not z.real("a", 1.0) and z.real("a", 0.0) and z.real("a", 0.0) and not z.real("a", None) and z.real("a", 0.0)
    assert not z.real("b", 0.0)                                     # each battery for itself
    assert not z.real("a", -5.0) and z.real("a", 0.0)
    assert not z.real("a", -12.0) and not z.real("a", 0.0)
    assert not z.real("a", 21.0) and not z.real("a", 0.0)           # from 21 °C to 0 at once: the reading was lost
    act = Actual(online=True, temp_c=0.0, temp_zero=True)
    assert cold_limit(CH, act, CAPS)[0].power_w == 1000 and "cold (0 °C)" in heat_note(act)
