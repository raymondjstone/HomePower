"""Price lists that come from an action: Nord Pool, Tibber, EnergyZero, easyEnergy (#811)."""
import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components", "homepower"))
from core import price_actions as pa  # noqa: E402
from core.rates import Slot  # noqa: E402

DAY = date(2026, 12, 24)
T = datetime(2026, 12, 24, tzinfo=timezone.utc)


def test_which_sensor_is_the_price_now():
    for platform, uid in (("nordpool", "SE3-current_price"), ("tibber", "home-id"), ("energyzero", "e_today_energy_current_hour_price"),
                          ("energyzero", "e_today_energy_all_in_current_price"), ("easyenergy", "e_today_energy_return_current_hour_price")):
        assert pa.is_price_now(platform, uid, "EUR/kWh"), uid
    for platform, uid, unit in (("nordpool", "SE3-next_price", "SEK/kWh"), ("energyzero", "e_today_gas_current_hour_price", "€/m³"),
                                ("tibber", "home-id_rt_power", "W"), ("octopus_energy", "x_current_price", "GBP/kWh"),
                                ("energyzero", "e_today_gas_current_hour_price", "€/kWh"), ("nordpool", "SE3-current_price", None)):
        assert not pa.is_price_now(platform, uid, unit), uid


def test_requests():
    day = {"config_entry": "e", "start": "2026-12-24", "end": "2026-12-24"}
    assert pa.requests("nordpool", "SE3-current_price", "e", {}, DAY) == [("get_prices_for_date", {"config_entry": "e", "date": "2026-12-24"})]
    assert pa.requests("tibber", "h", "e", {}, DAY) == [("get_prices", {"start": "2026-12-24T00:00:00", "end": "2026-12-25T00:00:00"})]
    assert pa.requests("energyzero", "e_today_energy_current_hour_price", "e", {}, DAY) == [("get_energy_prices", day | {"incl_vat": True})]
    assert pa.requests("energyzero", "e_today_energy_all_in_current_price", "e", {"electricity_price_interval": "quarter_hourly"}, DAY) == [
        ("get_energy_prices", day | {"incl_vat": True, "interval": "quarter", "price_type": "all_in"})]
    assert pa.requests("easyenergy", "e_today_energy_usage_current_hour_price", "e", {}, DAY) == [
        ("get_energy_usage_prices", day | {"incl_vat": True})]
    back = pa.requests("easyenergy", "e_today_energy_return_current_hour_price", "e", {}, DAY)
    assert [x[0] for x in back] == ["get_energy_return_prices"] * 2 and ["incl_vat" in x[1] for x in back] == [False, True]


def test_answers():
    def got(*a):
        return [(x.start, x.end, pytest.approx(x.price)) for x in pa.slots(*a, timezone.utc)]
    q, h = timedelta(minutes=15), timedelta(hours=1)
    assert got("nordpool", "SE3-current_price", (), {"SE3": [
        {"start": "2026-12-24T00:00:00+00:00", "end": "2026-12-24T00:15:00+00:00", "price": 321.5},
        {"start": "2026-12-24T00:15:00+00:00", "end": "2026-12-24T00:30:00+00:00", "price": -4}], "SE4": []}) == [
            (T, T + q, 0.3215), (T + q, T + 2 * q, -0.004)]
    hours = [{"start_time": f"2026-12-24T{x:02}:00:00.000+00:00", "price": 0.2 + x} for x in range(2)]
    one, two = {"prices": {"Home": hours}}, {"prices": {"Home": hours, "Cabin": hours[:1]}}
    assert got("tibber", "h", ("other",), one) == [(T, T + h, 0.2), (T + h, T + 2 * h, 1.2)]
    assert len(got("tibber", "h", (None, "Cabin"), two)) == 1 and got("tibber", "h", (None,), two) == []      # which home? not guessed
    for keys in ({"timestamp": "2026-12-24 00:00:00+00:00"},
                 {"timestamp": "2026-12-24 00:00:00+00:00", "start": "2026-12-24 00:00:00+00:00", "end": "2026-12-24 00:30:00+00:00"}):
        assert got("energyzero", "x", (), {"prices": [keys | {"price": 0.1}]}) == [(T, T + timedelta(minutes=30), 0.1)]
    for junk in (None, [], {}, {"prices": None}, {"prices": []}, {"SE3": None}):
        assert pa.slots("nordpool", "SE3-current_price", (), junk, None) == [] and pa.slots("tibber", "h", (), junk, None) == []


def test_merge_keeps_what_the_new_list_leaves_out():
    h = timedelta(hours=1)
    old = [Slot(T + i * h, T + (i + 1) * h, 1.0) for i in range(4)]
    new = [Slot(T + 2 * h, T + 3 * h, 2.0)]
    assert [x.price for x in pa.merge(old, new, T + h)] == [1.0, 2.0, 1.0]
