"""Round-trip efficiency per week (core/insights.Health): what a battery keeps is not lost."""
from core.insights import Health


def test_a_week_spent_charging_is_not_a_drop_in_efficiency():
    h = Health()
    # three ordinary weeks: 10 kWh in, 9 out, the battery ends each week where it began
    h.update("2026-W44", {"x1": (0.0, 0.0, 5.0)})
    h.update("2026-W45", {"x1": (10.0, 9.0, 5.0)})
    h.update("2026-W46", {"x1": (20.0, 18.0, 5.0)})
    h.update("2026-W47", {"x1": (30.0, 27.0, 5.0)})
    assert [v for _w, v in h.efficiency("x1")] == [90.0, 90.0, 90.0]
    # a winter week: 9 kWh in, nothing out, and it ends 8.1 kWh fuller - it kept the energy, it did not lose it
    h.update("2026-W48", {"x1": (39.0, 27.0, 13.1)})
    assert "2026-W47" not in dict(h.efficiency("x1")), h.efficiency("x1")          # (closed by this update)
    assert h.degraded("x1") is None, "a week with no discharge is not judged"
    # a week that cycled but ended fuller: (out + kept) / in
    h.update("2026-W49", {"x1": (49.0, 33.0, 16.7)})      # 10 in, 6 out, 3.6 kWh more held
    assert h.efficiency("x1")[-1] == ("2026-W48", 96.0)
    assert h.degraded("x1") is None


def test_a_real_drop_is_still_found_and_old_weeks_still_count():
    h = Health({"weeks": {"2026-W40": {"b": {"in": 10, "out": 9}}, "2026-W41": {"b": {"in": 10, "out": 9}},
                          "2026-W42": {"b": {"in": 10, "out": 9}}}, "base": {"b": {"in": 30, "out": 27, "stored": 5}},
               "base_week": "2026-W43"})
    assert [v for _w, v in h.efficiency("b")] == [90.0, 90.0, 90.0]        # saved before "stored" was kept: as they were
    h.update("2026-W44", {"b": (40.0, 33.0, 5.0)})                          # 10 in, 6 out, holds the same: 60 %
    assert h.efficiency("b")[-1] == ("2026-W43", 60.0) and "fell to 60%" in (h.degraded("b") or "")
    assert Health(h.dump()).base["b"]["stored"] == 5.0                       # kept over a restart


def test_a_battery_offline_at_the_start_of_the_week_learns_where_it_began():
    h = Health()
    h.update("2026-W44", {"a": (0.0, 0.0, None)})                           # offline as the week began
    h.update("2026-W44", {"a": (0.0, 0.0, 4.0)})                            # back, nothing moved yet: that is its start
    h.update("2026-W44", {"a": (2.0, 0.0, 5.8)})                            # charging: the start stays
    assert h.base["a"]["stored"] == 4.0
    h.update("2026-W45", {"a": (12.0, 9.0, 4.5)})
    assert h.efficiency("a") == [("2026-W44", 79.2)]                         # (9 out + 0.5 kWh more held) / 12 in
