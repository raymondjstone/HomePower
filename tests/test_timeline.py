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
