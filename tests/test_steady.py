"""The charge level the decisions are made with: no flicker, no short gaps (#1184)."""
import sys
from dataclasses import replace
from datetime import datetime, time, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "custom_components" / "homepower"))
from core.engine import DevIn, Settings, World, _set_to, compute  # noqa: E402
from core.goals import Goal  # noqa: E402
from core.grid import backup_desired  # noqa: E402
from core.models import Actual, Capabilities, DeviceConfig, Mode  # noqa: E402
from core.steady import Steady  # noqa: E402


def test_a_level_on_the_edge_of_a_point_does_not_go_back_and_forth():
    s = Steady()
    seen = [s.level("a", x, 60.0 * k) for k, x in enumerate([58, 59, 60, 59, 60, 59, 60, 61, 60, 61])]
    assert seen == [58, 59, 60, 60, 60, 60, 60, 61, 61, 61]


def test_a_real_turn_is_followed():
    s = Steady()
    assert [s.level("a", x, k) for k, x in enumerate([59, 60, 58, 57])] == [59, 60, 58, 57], "more than a point back is no flicker"
    assert s.level("a", 58, 10) == 57 and s.level("a", 58, 309) == 57 and s.level("a", 58, 310) == 58, "a point back that stays counts"
    assert s.level("a", 59, 311) == 59, "and from then on it goes that way"


def test_a_gap_is_bridged_for_a_short_while_only():
    s = Steady()
    assert s.level("a", None, 0) is None
    assert s.level("a", 40, 10) == 40 and s.level("a", None, 130) == 40 and s.level("a", None, 131) is None
    assert s.level("a", 39, 400) == 39 and s.level("a", 40, 401) == 40, "after a long gap there is nothing to compare it with"
    s.forget("a")
    assert s.level("a", None, 402) is None


def test_the_backup_reserve_waits_for_more_than_the_edge_of_a_point():
    caps = Capabilities(10000, 3000, 3000, 10)
    assert backup_desired(59, 60, caps).mode is Mode.CHARGE
    assert backup_desired(59, 60, caps, held=True).mode is Mode.HOLD and backup_desired(58, 60, caps, held=True).mode is Mode.CHARGE


def test_a_battery_that_does_not_report_its_mode_does_what_it_was_told():
    """The sharing of a limit and the solar steps were remembered only for one that says it charges, so they started afresh each time."""
    def dev(mode, commanded, maybe=(), did="a"):
        return DevIn(DeviceConfig(did, did, "x", Capabilities(10000, 3000, 3000, 10)),
                     Actual(True, soc=50.0, power_w=1200.0, mode=mode, maybe=maybe, set_power_w=1200), commanded=commanded, release_pending=True)
    assert _set_to(Mode.CHARGE, dev(None, Mode.CHARGE)) == 1200 == _set_to(Mode.CHARGE, dev(None, Mode.CHARGE, (Mode.CHARGE, Mode.HOLD)))
    assert _set_to(Mode.CHARGE, dev(None, None)) == 0 == _set_to(Mode.CHARGE, dev(None, Mode.CHARGE, (Mode.AUTO, Mode.HOLD)))

    def told(x, grid, zero=None):
        w = World(datetime(2026, 6, 1, 12, tzinfo=timezone.utc), [x], Settings(zero_import_device=zero), grid_w=grid,
                  goals=[] if zero else [Goal("g", frozenset(), 100, time(18), source="solar")])
        return compute(w).wants["a"]
    for zero, grid in ((None, -30.0), ("a", -30.0), ("a", 30.0)):
        a, b = (told(dev(m, Mode.CHARGE), grid, zero) for m in (Mode.CHARGE, None))
        assert (a.mode, a.power_w) == (b.mode, b.power_w), (zero, grid)
    assert told(dev(None, Mode.CHARGE), -30.0).power_w == 1200, "a small change is not sent"
    selling = replace(dev(None, Mode.DISCHARGE), actual=replace(dev(None, None).actual, power_w=-1200.0))
    known = replace(selling, actual=replace(selling.actual, mode=Mode.DISCHARGE))
    assert [told(x, 300.0, "a").power_w for x in (selling,)] == [told(x, 300.0, "a").power_w for x in (known,)]


def test_a_power_missing_for_a_reading_is_bridged_too():
    s = Steady()
    full = Actual(True, soc=50.0, power_w=700.0, pv_w=300.0)
    gone = Actual(True, soc=None, power_w=None, pv_w=None)
    assert s.reading("a", full, 0) == full
    assert s.reading("a", gone, 60) == full, "the last reading stands in"
    late = s.reading("a", gone, 61)
    assert (late.soc, late.power_w, late.pv_w) == (50.0, None, None), "a power changes faster than a charge level"
    assert s.reading("c", Actual(False), 62) == Actual(False), "a battery never read has no reading"
    assert s.reading("b", replace(full, pv_w=None), 0).pv_w is None, "one never read stays unknown"
    s.forget("a")
    assert s.reading("a", gone, 63) == gone and list(s.powers) == [("b", "power_w")]


def test_a_battery_that_does_not_answer_once_goes_on_with_what_it_was_doing():
    """The others took its share of the total charging limit at once, on top of what it went on taking (#1186)."""
    s = Steady()
    was = Actual(True, soc=50.0, power_w=3000.0, mode=Mode.CHARGE, set_power_w=3000)
    assert s.reading("a", was, 0) == was == s.reading("a", Actual(False), 60)
    assert not s.reading("a", Actual(False), 61).online and not s.reading("a", Actual(False, gone=True), 30).online
    assert s.reading("a", replace(was, power_w=2900.0), 70).power_w == 2900.0
    s.forget("a")
    assert not s.reading("a", Actual(False), 71).online


def test_a_split_that_no_reading_can_tell_apart_is_kept():
    """One battery close to full beside an empty one: the split of their limit changed at every reading, over 100 times in a morning (#1187)."""
    from core.engine import _same_split
    from core.planner import Alloc
    at = lambda h, m: datetime(2026, 6, 1, h, m, tzinfo=timezone.utc)  # noqa: E731

    def dev(did, w):
        return DevIn(DeviceConfig(did, did, "x", Capabilities(5000, 2000, 2000, 10)), Actual(True, soc=50.0, power_w=w, mode=Mode.CHARGE, set_power_w=w),
                     commanded=Mode.CHARGE, release_pending=True)
    allocs = [Alloc("a", at(12, 0), at(12, 30), 1300, 10.0, "g"), Alloc("b", at(12, 0), at(12, 30), 700, 10.0, "g"), Alloc("b", at(12, 30), at(14, 0), 2000, 10.0, "g")]
    devs = [dev("a", 1450), dev("b", 550)]
    assert _same_split(allocs, devs, at(12, 20)) == {"a": 1450, "b": 550}, "25 Wh of 5 kWh"
    assert _same_split(allocs, devs, at(12, 5)) == {}, "with most of the half-hour to go it matters"
    assert _same_split(allocs[1:], devs, at(12, 29)) == {}, "one the plan stops is stopped"
