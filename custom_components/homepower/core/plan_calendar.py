"""HomePower's plan as calendar events (the optional calendar entity, #290): the cheap-rate periods, what each battery is
planned to do (goals' charging, schedules, holds) and grid events (saving sessions), for Home Assistant's calendar and for
automations with a calendar trigger. Built from the Plan tab's look-ahead (coord_reports.preview_view). HA-free."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

MODE_WORDS = {"charge": "charge", "discharge": "discharge", "hold": "hold"}
CHEAP = "Cheap rate"
EVENT = "Grid event"


@dataclass(frozen=True)
class PlanEvent:
    start: datetime
    end: datetime
    summary: str
    description: str = ""
    uid: str = ""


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


def plan_events(preview: dict[str, Any], names: dict[str, str]) -> list[PlanEvent]:
    """The events in the look-ahead, sorted by start."""
    out: list[PlanEvent] = []
    cheap = [(a, b, True) for x in preview.get("prices") or [] if x.get("cheap")
             and (a := _dt(x.get("start"))) is not None and (b := _dt(x.get("end"))) is not None]
    for a, b, _k in _merge(cheap):
        out.append(PlanEvent(a, b, CHEAP, "The cheap rate", f"cheap-{a.isoformat()}"))
    for did, segs in (preview.get("segments") or {}).items():
        spans = []
        for sg in segs:
            mode = MODE_WORDS.get(str(sg.get("mode")))
            a, b = _dt(sg.get("start")), _dt(sg.get("end"))
            if mode is None or a is None or b is None:
                continue
            spans.append((a, b, (mode, sg.get("power_w"), sg.get("source") or "")))
        for a, b, (mode, w, src) in _merge(spans):
            name = names.get(did, did)
            power = f" at {w} W" if isinstance(w, int) and w > 0 else ""
            how = {"solar": " from solar", "both": " from solar and the grid"}.get(src, "")
            out.append(PlanEvent(a, b, f"{name}: {mode}", f"{name} is planned to {mode}{power}{how}", f"{did}-{mode}-{a.isoformat()}"))
    evs = [(a, b, True) for x in preview.get("events") or [] if (a := _dt(x.get("start"))) is not None and (b := _dt(x.get("end"))) is not None]
    for a, b, _k in _merge(evs):
        out.append(PlanEvent(a, b, EVENT, "A grid event (saving session): the batteries cover the house", f"event-{a.isoformat()}"))
    return sorted((e for e in out if e.end > e.start), key=lambda e: (e.start, e.summary))


def between(events: list[PlanEvent], start: datetime, end: datetime) -> list[PlanEvent]:
    return [e for e in events if e.end > start and e.start < end]


def current(events: list[PlanEvent], now: datetime) -> PlanEvent | None:
    """The event on now (the soonest-ending of those running), else the next one."""
    running = [e for e in events if e.start <= now < e.end]
    if running:
        return min(running, key=lambda e: e.end)
    return next((e for e in events if e.start > now), None)
