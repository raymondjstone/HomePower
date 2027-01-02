"""HomePower's plan as calendar events (the optional calendar entity, #290): the cheap-rate periods, what each battery is
planned to do (goals' charging, schedules, holds) and grid events (saving sessions), for Home Assistant's calendar and for
automations with a calendar trigger. Built from the Plan tab's look-ahead (coord_reports.preview_view). HA-free."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

MODE_WORDS = {"charge": "charge", "discharge": "discharge", "hold": "hold"}
CHEAP = "Cheap rate"
EVENT = "Grid event"
_AT_W = re.compile(r" at (\d+) W")
SAME_POWER = 0.1         # a planned power this much nearer or further is not a new event


@dataclass(frozen=True)
class PlanEvent:
    start: datetime
    end: datetime
    summary: str
    description: str = ""
    uid: str = ""
    sent: bool = True        # (False: a monitor-only battery's, which is told nothing, #1241)


def _dt(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        return None


def _merge(spans: list[tuple[datetime, datetime, Any]]) -> list[tuple[datetime, datetime, Any]]:
    """Back-to-back spans with the same key become one."""
    out: list[tuple[datetime, datetime, Any]] = []
    for a, b, k in sorted(spans, key=lambda x: x[0]):
        if out and out[-1][2] == k and out[-1][1] >= a:
            out[-1] = (out[-1][0], max(out[-1][1], b), k)
        else:
            out.append((a, b, k))
    return out


def plan_events(preview: dict[str, Any], names: dict[str, str], watched: frozenset[str] = frozenset()) -> list[PlanEvent]:
    """The events in the look-ahead, sorted by start. `watched`: the monitor-only batteries, whose entries say that nothing is sent."""
    out: list[PlanEvent] = []
    # cheap half-hours from the prices, and from the cheap window where no price is known (a "price now" sensor, #584)
    cheap = [(a, b, True) for x in [*(x for x in preview.get("prices") or [] if x.get("cheap")), *(preview.get("cheap") or [])]
             if (a := _dt(x.get("start"))) is not None and (b := _dt(x.get("end"))) is not None]
    for a, b, _k in _merge(cheap):
        out.append(PlanEvent(a, b, CHEAP, "The cheap rate", f"cheap-{a.isoformat()}"))
    for did, segs in (preview.get("segments") or {}).items():
        spans = []
        for sg in segs:
            mode = MODE_WORDS.get(str(sg.get("mode")))
            a, b = _dt(sg.get("start")), _dt(sg.get("end"))
            if mode is None or a is None or b is None or sg.get("source") == "grid event":      # (an entry of its own, below)
                continue
            spans.append((a, b, (mode, sg.get("power_w"), sg.get("shared_w"), str(sg.get("via") or ""), str(sg.get("source") or ""))))
        for a, b, (mode, w, shared, via, src) in _merge(spans):
            name = names.get(did, did)
            power = (f" at {w} W" if isinstance(w, int) and w > 0
                     else f" (its share of {shared} W)" if isinstance(shared, int) and shared > 0 else "")
            how = {"solar": " from spare solar only", "both": " from solar and the grid"}.get(via, "")     # (a charge's energy)
            why = (f" (schedule {src[9:]})" if src.startswith("schedule ") else " (for a goal)" if src == "goal plan"
                   else f" ({src})" if src in ("manual override", "paid to import", "free electricity")
                   else " (emptied before its full charge, two days at most)" if src == "emptying" else "")
            out.append(PlanEvent(a, b, f"{name}: {mode}", f"{name} is planned to {mode}{power}{how}{why}"
                                 + (": monitor-only, so it is sent nothing" if did in watched else ""), f"{did}-{mode}-{a.isoformat()}", did not in watched))
    evs = [(a, b, True) for x in preview.get("events") or [] if (a := _dt(x.get("start"))) is not None and (b := _dt(x.get("end"))) is not None]
    for a, b, _k in _merge(evs):
        out.append(PlanEvent(a, b, EVENT, "A grid event (saving session)" + ("" if names and watched >= names.keys() else ": the batteries cover the house"), f"event-{a.isoformat()}"))
    return sorted((e for e in out if e.end > e.start), key=lambda e: (e.start, e.summary))


def carried(events: list[PlanEvent], before: list[PlanEvent], now: datetime) -> list[PlanEvent]:
    """`events` with those under way keeping the start they had in `before` (the last look): the look-ahead begins at the time
    it is made, so an event under way would start again at every look, and a calendar trigger fire again (#1097)."""
    out = []
    for e in events:
        was = max((b for b in before if b.summary == e.summary and b.start < e.start <= b.end), key=lambda b: b.start, default=None) if e.start <= now else None
        if was is not None:
            text = was.description if _alike(was.description, e.description) else e.description
            e = replace(e, start=was.start, uid=was.uid, description=text)
        out.append(e)
    return sorted(out, key=lambda e: (e.start, e.summary))


def _alike(a: str, b: str) -> bool:
    """The same words, with about the same power (a goal's is worked out afresh every minute)."""
    x, y = _AT_W.search(a), _AT_W.search(b)
    return bool(x and y and _AT_W.sub("", a) == _AT_W.sub("", b) and abs(int(x[1]) - int(y[1])) <= SAME_POWER * int(x[1]))


def between(events: list[PlanEvent], start: datetime, end: datetime) -> list[PlanEvent]:
    return [e for e in events if e.end > start and e.start < end]


def current(events: list[PlanEvent], now: datetime) -> PlanEvent | None:
    """The event on now (the soonest-ending of those running), else the next one."""
    running = [e for e in events if e.start <= now < e.end]
    if running:
        return min(running, key=lambda e: e.end)
    return next((e for e in events if e.start > now), None)
