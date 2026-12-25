"""Look ahead: what will each battery do over the next hours, and where do schedules clash?"""
from __future__ import annotations
from typing import Any

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .models import Mode
from .planner import Alloc
from .schedule import ScheduleEntry, resolve_entry


@dataclass
class Segment:
    start: datetime
    end: datetime
    mode: str
    power_w: int | None
    source: str
    shared_w: int | None = None    # a total the schedule shares between its batteries (each one's part depends on charge then)
    via: str = ""                  # a charge schedule's energy: "grid", "solar" (spare solar only) or "both"


def _cuts(schedules: list[ScheduleEntry], start: datetime, hours: int) -> list[datetime]:
    """The moments a schedule's window starts or ends in the look-ahead (one at 05:20 is not on a quarter hour)."""
    times = {t for e in schedules if e.enabled and not e.all_day for t in (e.start, e.end)}
    days = [start.date() + timedelta(days=i) for i in range(-1, hours // 24 + 3)]
    out = {datetime.combine(d, t, start.tzinfo).replace(fold=f) for d in days for t in times for f in (0, 1)}
    return sorted(c.astimezone(timezone.utc) if start.tzinfo else c for c in out)


def _steps(start: datetime, hours: int, step_min: int, cuts: list[datetime] | None = None) -> Iterator[tuple[datetime, datetime]]:
    """(from, to) pieces of the look-ahead, cut on the clock (quarter hours) and not counted from the minute it was asked
    for: otherwise a 23:30 start asked about at 08:08 would show as 23:38. Counted in real time and given back on the home's
    clock, so the hour the clocks repeat is walked twice and the one they skip not at all. `cuts`: more moments to cut at."""
    zone = start.tzinfo
    t = start.astimezone(timezone.utc) if zone else start
    end = t + timedelta(hours=hours)
    more = sorted(cuts or [], reverse=True)
    while t < end:
        nxt = t - timedelta(minutes=t.minute % step_min, seconds=t.second, microseconds=t.microsecond) + timedelta(minutes=step_min)
        while more and more[-1] <= t:
            more.pop()
        nxt = min(nxt, end, more[-1] if more else end)
        yield (t.astimezone(zone), nxt.astimezone(zone)) if zone else (t, nxt)
        t = nxt


def preview(
    schedules: list[ScheduleEntry], device_ids: list[str], start: datetime, hours: int = 24, step_min: int = 15,
    condition_ok: Callable[[str], bool] | None = None, away: bool = False, allocs: list[Alloc] | None = None,
) -> dict[str, list[Segment]]:
    """Per battery, merged segments of schedule (or planned goal) behaviour. Gaps mean 'no instruction'."""
    out: dict[str, list[Segment]] = {d: [] for d in device_ids}
    for t, nxt in _steps(start, hours, step_min, _cuts(schedules, start, hours)):
        for did in device_ids:
            e = resolve_entry(schedules, did, t, condition_ok, away)
            key: tuple[str, int | None, str, int | None, str] | None
            if e is not None:
                shared = e.total_power_w if e.desired.mode in (Mode.CHARGE, Mode.DISCHARGE) else None
                via = e.source if e.desired.mode is Mode.CHARGE else ""
                key = (e.desired.mode.value, None if shared else e.desired.power_w, f"schedule {e.id}", shared or None, via)
            else:
                # two goals on one battery may plan the same half-hour: it is sent the larger, not both added up (#313)
                p = max((a.power_w for a in (allocs or []) if a.device_id == did and a.start <= t < a.end), default=0)
                key = (Mode.CHARGE.value, p, "goal plan", None, "grid") if p else None
            segs = out[did]
            if key is None:
                continue
            if segs and segs[-1].end == t and (segs[-1].mode, segs[-1].power_w, segs[-1].source, segs[-1].shared_w, segs[-1].via) == key:
                segs[-1].end = nxt
            else:
                segs.append(Segment(t, nxt, *key))
    return out


def find_conflicts(
    schedules: list[ScheduleEntry], device_ids: list[str], start: datetime, hours: int = 48, step_min: int = 15,
    condition_ok: Callable[[str], bool] | None = None, away: bool = False,
) -> list[dict[str, Any]]:
    """Times where two enabled schedules tie for the top priority but ask for different things."""
    found: dict[tuple[Any, ...], dict[str, Any]] = {}
    for t, nxt in _steps(start, hours, step_min, _cuts(schedules, start, hours)):
        for did in device_ids:
            hits = [
                e for e in schedules
                if e.applies(did, t) and (e.presence == "any" or (e.presence == "away") == away)
                and (not e.condition_entity or condition_ok is None or condition_ok(e.condition_entity))
            ]
            if len(hits) < 2:
                continue
            top = max((e.priority, e.on_date is not None) for e in hits)
            tied = [e for e in hits if (e.priority, e.on_date is not None) == top]
            if len({(e.desired.mode, e.desired.power_w) for e in tied}) > 1:
                ids = tuple(sorted(e.id for e in tied))
                key = (did, ids)
                if key in found and found[key]["end"] == t:
                    found[key]["end"] = nxt
                else:
                    found[(did, ids, t)] = {"device_id": did, "schedules": list(ids), "start": t, "end": nxt}
                    found[key] = found[(did, ids, t)]
    return sorted({id(v): v for v in found.values()}.values(), key=lambda c: c["start"])
