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


def test_the_batterys_own_counters_are_used_and_never_mixed_with_homepowers():
    h = Health()
    # HomePower's counting at the start of the week, the battery's own counters (much larger lifetime totals) by its end
    h.update("2026-W44", {"x1": (5.0, 4.0, 5.0, False)})
    h.update("2026-W44", {"x1": (500.0, 440.0, 5.0, True)})        # it began reporting its own: the week starts again here
    h.update("2026-W45", {"x1": (510.0, 449.0, 5.0, True)})
    assert h.efficiency("x1") == [("2026-W44", 90.0)]                 # judged on its own counters only
    assert Health(h.dump()).base["x1"]["own"] == 1.0                   # kept over a restart
    # a week whose counter jumped (x10 steps after a firmware update) is not judged
    h.update("2026-W46", {"x1": (5100.0, 449.0, 5.0, True)})
    assert [w for w, _v in h.efficiency("x1")] == ["2026-W44"]                # W45: 510 -> 5100, not judged
    # a week that began on its own counters and ends on HomePower's (it stopped reporting them) is not judged either
    h.update("2026-W47", {"x1": (5110.0, 458.0, 5.0, True)})
    h.update("2026-W47", {"x1": (12.0, 11.0, 5.0, False)})
    h.update("2026-W48", {"x1": (22.0, 20.0, 5.0, False)})
    assert [w for w, _v in h.efficiency("x1")] == ["2026-W44", "2026-W46", "2026-W47"]   # W47 restarted on HomePower's when it switched


def test_switching_to_the_batterys_own_counters_is_not_a_drop():
    h = Health({"weeks": {w: {"x1": {"in": 10, "out": 10}} for w in ("2026-W40", "2026-W41", "2026-W42")}})   # 100%: inflated
    h.update("2026-W43", {"x1": (500.0, 440.0, 5.0, True)})
    h.update("2026-W44", {"x1": (510.0, 449.0, 5.0, True)})        # the first week on its own counters: 90%
    assert h.efficiency("x1")[-1] == ("2026-W43", 90.0)
    assert h.degraded("x1") is None, "not compared with HomePower's (inflated) weeks"
    for i, w in enumerate(("2026-W45", "2026-W46", "2026-W47")):
        h.update(w, {"x1": (520.0 + 10 * i, 458.0 + 9 * i if i < 2 else 458.0 + 9 + 6, 5.0, True)})
    assert h.degraded("x1") and "fell to 60%" in h.degraded("x1")    # a real drop on its own counters is still found


def test_a_week_with_more_out_than_in_is_no_figure_and_raises_no_false_warning():
    # the user's Ultra X: a week that read over 100 % (what it held at the start not recorded), then 77 %, then 73 %.
    # Shown as 100 % it lifted the weeks before to "about 88.6 %" and warned of a fall from it.
    h = Health({"weeks": {"2026-W46": {"u": {"in": 2.0, "out": 3.0}}, "2026-W47": {"u": {"in": 10.0, "out": 7.72, "stored": 0.0}}},
                "base": {"u": {"in": 12.0, "out": 10.72, "stored": 5.0}}, "base_week": "2026-W48"})
    h.update("2026-W49", {"u": (22.0, 18.0, 5.0)})                        # 10 in, 7.28 out, holds the same: 72.8 %
    assert h.efficiency("u") == [("2026-W47", 77.2), ("2026-W48", 72.8)], h.efficiency("u")
    assert h.degraded("u") is None, h.degraded("u")
    # a little over 100 % is rounding in what it holds (read from its charge level): 100 %
    h2 = Health({"weeks": {"2026-W40": {"b": {"in": 10.0, "out": 9.0, "stored": 1.3}}}})
    assert h2.efficiency("b") == [("2026-W40", 100.0)]
    # ...shown, but no baseline: the same Ultra X with a week of 102 % (it read exactly 100 % live) warns of nothing
    h3 = Health({"weeks": {"2026-W46": {"u": {"in": 2.0, "out": 2.04}}, "2026-W47": {"u": {"in": 10.0, "out": 7.72}},
                           "2026-W48": {"u": {"in": 10.0, "out": 7.27}}}})
    assert h3.efficiency("u") == [("2026-W46", 100.0), ("2026-W47", 77.2), ("2026-W48", 72.7)] and h3.degraded("u") is None
    h3.weeks["2026-W49"] = {"u": {"in": 10.0, "out": 10.1}}                # the latest at 100 %: nothing fell
    h3.weeks["2026-W45"] = {"u": {"in": 10.0, "out": 9.0}}
    assert h3.degraded("u") is None
    del h3.weeks["2026-W49"]; h3.weeks["2026-W50"] = {"u": {"in": 10.0, "out": 5.0}}   # a real fall is still found
    assert "fell to 50%" in (h3.degraded("u") or ""), h3.degraded("u")
