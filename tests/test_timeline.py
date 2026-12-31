"""One battery's timeline (core/timeline.py)."""
from core.timeline import timeline


def test_merged_newest_first():
    dec = [{"t": "2026-12-03T01:00:00+00:00", "did": "a", "mode": "charge", "power_w": 2000, "reason": "goal plan",
            "inputs": {"charge_pct": 40, "price_now": 0.07, "paused": False, "notes": ["x"], "away": False}},
           {"t": "2026-12-03T02:00:00+00:00", "did": "b", "mode": "hold", "reason": "x", "inputs": {}},
           {"t": "2026-12-03T03:00:00+00:00", "did": "a", "mode": None, "power_w": None, "reason": "handing back"}]
    ev = [("2026-12-03T01:00:05+00:00", "a", "applied charge 2000 W"), ("2026-12-03T01:30:00+00:00", "b", "other"), ["bad"]]
    tl = timeline("a", dec, ev)
    assert [x["kind"] for x in tl] == ["decision", "event", "decision"]
    assert tl[0]["text"] == "auto: handing back" and tl[2]["text"] == "charge 2000 W: goal plan"
    assert tl[2]["inputs"] == {"charge_pct": 40, "price_now": 0.07}
    assert len(timeline("a", dec, ev, limit=1)) == 1 and timeline("z", dec, ev) == []


def test_sorted_as_instants_and_bad_times_last():
    dec = [{"t": "2026-10-25T01:30:00+01:00", "did": "a", "mode": "hold", "reason": "first"},
           {"t": "2026-10-25T01:10:00+00:00", "did": "a", "mode": "hold", "reason": "second"},
           {"t": "junk", "did": "a", "mode": "hold", "reason": "odd"}]
    assert [x["text"] for x in timeline("a", dec, [])] == ["hold: second", "hold: first", "hold: odd"]


def test_what_was_only_planned_is_marked():
    """A monitor-only battery (paused, a test run) was not told it (#1246)."""
    dec = [{"t": f"2026-12-31T1{i}:00:00+00:00", "did": "a", "mode": "charge", "power_w": 2000, "reason": "goal", **more}
           for i, more in enumerate(({}, {"unsent": ""}, {"unsent": "monitor_only"}, {"unsent": "test_run"}))]
    assert [x["text"] for x in timeline("a", dec, [])] == ["charge 2000 W: goal (planned, not sent: test run)", "charge 2000 W: goal (planned, not sent: monitor only)",
                                                           "charge 2000 W: goal", "charge 2000 W: goal"]


def test_every_reason_for_not_sending_an_order_has_words():
    """What the coordinator can answer (_why_unsent), in Details' timeline and in the panel (#1274)."""
    import re
    from pathlib import Path

    from core.timeline import UNSENT
    root = Path(__file__).parent.parent / "custom_components" / "homepower"
    src = (root / "coordinator.py").read_text(encoding="utf8")
    body = src[src.index("def _why_unsent"):src.index("def _note_decision")]
    given = {w for line in body.splitlines() if "return" in line for w in re.findall(r'"([a-z_]+)"', line)}
    panel = (root / "frontend" / "panel-diag.js").read_text(encoding="utf8")
    assert given >= {"offline", "limit", "waiting"} and given <= {*UNSENT, "paused"}, given
    assert all(re.search(rf"\b{w}: _t\(", panel) for w in given), given
