"""Corners of the HA-free core that the other tests did not reach: each one a real situation, checked for what it should do."""
from datetime import datetime, time, timedelta, timezone

import pytest

from core.device_settings import anker_write_plan
from core.insights import GridEvents, Health
from core.modbus_map import MapError, parse_map
from core.pv_health import PvHealth
from core.rates import RateTable
from core.report import ecoflow_report
from core.serde import ValidationError, check_new_device, device_from_dict, goal_from_dict, schedule_from_dict
from core.solar_forecast import SolarForecastLog
from core.solar_room import SolarDay
from core.weather import TempLog

UTC = timezone.utc


def test_register_map_function_code_must_be_3_or_4():
    with pytest.raises(MapError, match="fc must be 3"):
        parse_map({"soc": {"addr": 1, "type": "u16", "fc": 6}, "power": {"addr": 2, "type": "i16"}})
    with pytest.raises(MapError, match="fc must be 3"):
        parse_map({"soc": {"addr": 1, "type": "u16", "fc": "holding"}, "power": {"addr": 2, "type": "i16"}})


def test_x1_limit_is_not_offered_before_the_word_order_is_known():
    regs = {a: 0 for a in range(10060, 10090)}
    with pytest.raises(ValueError, match="does not have that setting"):
        anker_write_plan(True, "export_limit", 800, regs, None, controlled=False)


def test_efficiency_warning_only_for_a_real_drop():
    h = Health()
    h.weeks = {w: {"a": {"in": 10.0, "out": 9.0}} for w in ("2026-W40", "2026-W41", "2026-W42", "2026-W43")}
    assert h.degraded("a") is None                                   # steady at 90%: nothing to say
    h.weeks["2026-W44"] = {"a": {"in": 10.0, "out": 7.0}}
    assert h.efficiency("a")[-1][1] < 80 and "fell to" in (h.degraded("a") or "")


def test_outages_before_the_cutoff_are_left_out():
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    ev = GridEvents()
    ev.observe("a", "A", True, now - timedelta(days=10), 80)
    ev.observe("a", "A", False, now - timedelta(days=10) + timedelta(minutes=30), 70)
    ev.observe("a", "A", True, now - timedelta(hours=2), 60)
    ev.observe("a", "A", False, now - timedelta(hours=1), 50)
    count, mins = ev.outages_since((now - timedelta(days=7)).isoformat(), now)
    assert count == 1 and round(mins) == 60


def test_solar_string_health_forgets_a_battery_and_ignores_short_readings():
    h = PvHealth()
    h._quiet[("a", 1)] = [1.0]
    h._quiet[("b", 1)] = [1.0]
    h.forget("a")
    assert list(h._quiet) == [("b", 1)]
    h.observe("a", "2026-11-29", ((300.0, 2.0),) * 3, 100.0)       # fewer than eight strings: no reading
    assert "a" not in h.days


def test_cheap_window_all_day_ends_a_day_later():
    rt = RateTable(peak=30, offpeak=7, offpeak_start=time(0, 0), offpeak_end=time(12, 0), extra_windows=[(time(12, 0), time(0, 0))])
    now = datetime(2026, 11, 29, 9, tzinfo=UTC)
    end = rt.cheap_window_end(now)
    assert end is not None and end >= now + timedelta(hours=24)       # back-to-back windows all day: no end within a day


def test_ecoflow_report_mixed_results():
    res = [{"ok": True, "reaction_s": 30}, {"ok": False}, {"ok": False}, {"ok": True, "reaction_s": 50}]
    r = ecoflow_report(res, 90, 1200, "ok")
    assert r["sent"] == 4 and r["worked"] == 2 and "Mixed results" in r["advice"]


MODES = {"auto": "Auto", "charge": "Charge", "discharge": "Discharge", "hold": "Hold"}


def test_entities_battery_connection_and_mode_names():
    base = {"device_id": "c", "name": "C", "kind": "custom", "capacity_wh": 5000, "max_charge_w": 2000, "max_discharge_w": 2000,
            "entities": {"soc": "sensor.s", "power": "sensor.p", "mode": "select.m", "set_power": "number.n"}}
    from core.serde import _connection
    assert _connection("entities", {"host": "ignored"}) == {}           # a battery read through entities has no connection
    assert device_from_dict({**base, "mode_map": MODES}).extra["mode_map"] == MODES
    with pytest.raises(ValidationError, match="mode name is too long"):
        device_from_dict({**base, "mode_map": {**MODES, "auto": "A" * 300}})


def test_solar_forecast_hours_must_be_a_whole_day():
    log = SolarForecastLog()
    log.note_hours("2026-11-29", [1.0] * 23)
    log.note_hours("2026-11-29", "not a list")       # type: ignore[arg-type]
    assert "2026-11-29" not in log.days


def test_solar_room_no_energy_for_an_empty_span():
    d = SolarDay(sunrise=datetime(2026, 6, 1, 5, tzinfo=UTC), sunset=datetime(2026, 6, 1, 21, tzinfo=UTC), forecast_kwh=20)
    noon = datetime(2026, 6, 1, 13, tzinfo=UTC)
    assert d.energy(noon, noon) == 0.0 and d.energy(noon, noon - timedelta(hours=1)) == 0.0
    assert d.energy(noon - timedelta(hours=1), noon) > 0


def test_temperature_log_keeps_sixty_days():
    log = TempLog()
    start = datetime(2026, 1, 1)
    for i in range(70):
        log.add((start + timedelta(days=i)).strftime("%Y-%m-%d"), 5.0)
    assert len(log.days) == TempLog.KEEP and min(log.days) == (start + timedelta(days=10)).strftime("%Y-%m-%d")


@pytest.mark.parametrize("length, words", [(80, None), (81, "name is too long"), (97, "name is too long"), (300, "name is too long")])
def test_a_long_battery_name_is_refused_as_a_name_not_as_an_id(length, words):
    """Configure makes the id from the name: the one who typed the name never saw an id (#1290)."""
    raw = {"device_id": "x" * length, "name": "x" * length}
    if words is None:
        check_new_device(raw, {})
        return
    with pytest.raises(ValidationError, match=words):
        check_new_device(raw, {})


def test_a_blank_name_is_asked_for_as_a_name():
    """A name of only spaces, typed in Configure: its form has no "id" (#1291)."""
    with pytest.raises(ValidationError, match="give the schedule a name"):
        schedule_from_dict({"id": "  ", "start": "01:00", "end": "05:00", "mode": "charge"})
    with pytest.raises(ValidationError, match="give the goal a name"):
        goal_from_dict({"id": "", "target_soc": 90, "by": "07:00"})
