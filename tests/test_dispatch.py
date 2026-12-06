"""Intelligent Octopus extra cheap slots (#122)."""
from datetime import datetime, timedelta, timezone

from core.dispatch import dispatch_windows, find_entity, overlay, running
from core.engine import DISPATCH_REASON, DevIn, Settings, World, compute
from core.models import Actual, Capabilities, Desired, DeviceConfig, Mode
from core.rates import RateTable, Slot

UTC = timezone.utc
T = datetime(2026, 11, 10, 18, 0, tzinfo=UTC)
H = timedelta(hours=1)


def test_find_entity_picks_the_octopus_dispatching_sensor():
    ids = ["binary_sensor.door", "binary_sensor.octopus_energy_a_1234_intelligent_dispatching", "binary_sensor.octopus_energy_a_1234_saving_sessions"]
    assert find_entity(ids) == "binary_sensor.octopus_energy_a_1234_intelligent_dispatching"
    assert find_entity(["binary_sensor.door"]) == ""


def test_dispatch_windows_read_merged_and_damaged_ones_dropped():
    attrs = {"planned_dispatches": [
        {"start": "2026-11-10T19:00:00+00:00", "end": "2026-11-10T19:30:00+00:00", "charge_in_kwh": -1.2},
        {"start": "2026-11-10T19:15:00+00:00", "end": "2026-11-10T20:00:00+00:00"},       # overlaps: merged
        {"start": "2026-11-10T22:00:00", "end": "2026-11-10T22:30:00"},                     # no zone: read in the local zone
        {"start": "2026-11-10T23:00:00+00:00", "end": "2026-11-10T22:00:00+00:00"},       # ends before it starts
        {"start": "2026-11-10T00:00:00+00:00", "end": "2026-11-11T00:00:00+00:00"},       # a whole day: damaged
        {"start": "junk"}, "x"]}
    tz = timezone(timedelta(hours=1))
    assert dispatch_windows(attrs, tz) == [(T + H, T + 2 * H), (T + 3 * H, T + 3.5 * H)]
    assert dispatch_windows(None) == [] and dispatch_windows({"planned_dispatches": "x"}) == []


def test_a_bump_charge_is_not_a_cheap_dispatch():
    """#336: only Octopus's smart charging is billed at the cheap rate; a bump charge is at the normal rate (as the Octopus
    Energy integration takes it: no source counts as smart)."""
    w = lambda src: {"start": "2026-11-10T19:00:00+00:00", "end": "2026-11-10T19:30:00+00:00", **({} if src is None else {"source": src})}
    for src in ("smart-charge", "SMART", None):
        assert dispatch_windows({"planned_dispatches": [w(src)]}) == [(T + H, T + 1.5 * H)], src
    for src in ("bump-charge", "boost", "Bump-Charge"):
        assert dispatch_windows({"planned_dispatches": [w(src)]}) == [], src
    assert running([(T, T + H)], T) and not running([(T, T + H)], T + H)


def test_overlay_cuts_the_dispatch_out_of_the_price_slots():
    slots = [Slot(T, T + H, 0.30), Slot(T + H, T + 2 * H, 0.25)]
    out = overlay(slots, [(T + 0.5 * H, T + 1.25 * H)], 0.07)
    assert [(s.start, s.end, s.price) for s in out] == [
        (T, T + 0.5 * H, 0.30), (T + 0.5 * H, T + 1.25 * H, 0.07), (T + 1.25 * H, T + 2 * H, 0.25)]
    assert overlay(slots, [], 0.07) == slots
    apart = overlay([Slot(T + 3 * H, T + 4 * H, 0.3)], [(T, T + H)], 0.07)          # a slot the dispatch does not touch is kept
    assert [(s.start, s.price) for s in apart] == [(T, 0.07), (T + 3 * H, 0.3)]
    inside = overlay([Slot(T, T + 2 * H, 0.3)], [(T + 0.5 * H, T + H)], 0.07)          # a window inside one slot splits it in three
    assert [s.price for s in inside] == [0.3, 0.07, 0.3]
    # a fixed tariff: the dispatch is priced cheap, the rest is the fixed rate
    rt = RateTable(overlay([], [(T, T + H)], 0.07), peak=0.3, offpeak=0.07)
    assert rt.price_at(T + 0.5 * H) == 0.07 and rt.price_at(T + 2 * H) == 0.3


def _dev(did, soc=60.0, power=-500.0):
    caps = Capabilities(10000, 3000, 3000, 10)
    return DevIn(DeviceConfig(did, did, "x", caps, extra={}), Actual(online=True, soc=soc, power_w=power, mode=Mode.AUTO))


def test_batteries_are_held_during_a_dispatch_and_the_zero_import_battery_too():
    w = World(now=T, devices=[_dev("a"), _dev("z")], grid_w=6000.0, dispatching=True,
              settings=Settings(import_limit_w=None, zero_import_device="z"))
    res = compute(w)
    assert res.wants["a"] == Desired(Mode.HOLD) and DISPATCH_REASON in res.reasons["a"]
    assert res.wants["z"] == Desired(Mode.HOLD) and res.reasons["z"].startswith("zero-import, held")
    # no dispatch: the zero-import battery follows the meter and the other is left alone
    res = compute(World(now=T, devices=[_dev("a"), _dev("z")], grid_w=6000.0, settings=Settings(import_limit_w=None, zero_import_device="z")))
    assert "a" not in res.wants and res.wants["z"].mode is Mode.DISCHARGE
    # a battery charging itself during the dispatch (its own cheap-rate setting) is left to it
    res = compute(World(now=T, devices=[_dev("a", power=2000.0)], grid_w=6000.0, dispatching=True, settings=Settings(import_limit_w=None)))
    assert "a" not in res.wants
