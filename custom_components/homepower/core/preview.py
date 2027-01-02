"""Look ahead: what will each battery do over the next hours, and where do schedules clash?"""
from __future__ import annotations
from typing import Any

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .models import Capabilities, Desired, Mode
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
    both = (datetime.combine(d, t, start.tzinfo).replace(fold=f) for d in days for t in times for f in (0, 1))
    # (real time before they go in a set: in one zone the two times of a repeated hour are equal, and the second was lost, #1175)
    return sorted({c.astimezone(timezone.utc) if start.tzinfo else c for c in both})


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


def carries_out(caps: Capabilities, has_solar: bool | None, e: ScheduleEntry) -> bool:
    """Will this battery be told anything by this schedule? One that cannot do its mode on command is left alone (as
    core/engine.py does), but for spare solar only: there Hold does, letting its own panels charge it (#945)."""
    if (e.desired.mode is Mode.CHARGE and e.source == "solar" and (Mode.CHARGE not in caps.supported_modes or not caps.power_control)
            and Mode.HOLD in caps.supported_modes):
        return has_solar is not False
    return e.desired.mode in caps.supported_modes


def preview(
    schedules: list[ScheduleEntry], device_ids: list[str], start: datetime, hours: int = 24, step_min: int = 15,
    condition_ok: Callable[[str], bool] | None = None, away: bool = False, allocs: list[Alloc] | None = None,
    does: Callable[[str, ScheduleEntry], bool] | None = None, overrides: dict[str, tuple[Desired, datetime]] | None = None,
    events: list[tuple[datetime, datetime]] | None = None, event_w: dict[str, int] | None = None,
    paid: list[tuple[datetime, datetime]] | None = None, paid_w: dict[str, int] | None = None,
    empty: tuple[str, datetime] | None = None, cheap: list[tuple[datetime, datetime]] | None = None,
    free: list[tuple[datetime, datetime]] | None = None,
) -> dict[str, list[Segment]]:
    """Per battery, merged segments of schedule (or planned goal) behaviour. Gaps mean 'no instruction'. `does`: whether a
    battery is told anything by a schedule (carries_out). `overrides`: what each is told by hand and until when, which comes
    before all of it (#949). `events`: the grid events (saving sessions) known of: each battery in `event_w` runs the house
    at up to that power then, and any other is on its own control, whatever the schedules say (#950).
    `paid`: when importing pays (a price below zero): each battery in `paid_w` charges at that power, unless a schedule
    says what it does (#951). `empty`: the battery being emptied before its full charge, and until when at the latest: that
    comes before its schedules, and it is held in the `cheap` hours (#1252). `free`: free electricity sessions, which do as `paid` (#1442)."""
    forced = overrides or {}
    ends = [until.astimezone(timezone.utc) if start.tzinfo else until for _, until in forced.values()]
    ends += [x.astimezone(timezone.utc) if start.tzinfo else x for span in [*(events or []), *(paid or []), *(free or []), *(cheap or [] if empty else [])] for x in span]
    ends += [empty[1].astimezone(timezone.utc) if start.tzinfo else empty[1]] if empty else []
    cheaply = [(a.timestamp(), b.timestamp()) for a, b in cheap or []]
    sessions = [(a.timestamp(), b.timestamp()) for a, b in events or []]
    paying = [(a.timestamp(), b.timestamp()) for a, b in paid or []]
    gratis = [(a.timestamp(), b.timestamp()) for a, b in free or []]
    out: dict[str, list[Segment]] = {d: [] for d in device_ids}
    for t, nxt in _steps(start, hours, step_min, _cuts(schedules, start, hours) + ends):
        event = any(a <= t.timestamp() < b for a, b in sessions)
        given = any(a <= t.timestamp() < b for a, b in gratis)
        pays = given or any(a <= t.timestamp() < b for a, b in paying)
        on = [e for e in schedules if e.on(t)]          # (asked once for the moment, not for each battery, #947)
        for did in device_ids:
            e = resolve_entry(on, did, t, condition_ok, away)
            key: tuple[str, int | None, str, int | None, str] | None
            if did in forced and t.timestamp() < forced[did][1].timestamp():      # (the clock may be put back meanwhile)
                want = forced[did][0]
                key = (want.mode.value, want.power_w, "manual override", None, "") if want.mode is not Mode.AUTO else None
            elif event:
                key = (Mode.DISCHARGE.value, event_w[did], "grid event", None, "") if event_w and did in event_w else None
            elif empty and did == empty[0] and t.timestamp() < empty[1].timestamp() and not pays:
                low = any(a <= t.timestamp() < b for a, b in cheaply)
                key = (Mode.HOLD.value if low else Mode.DISCHARGE.value, None, "emptying", None, "")
            elif e is not None and does is not None and not does(did, e):
                key = None
            elif e is not None:
                shared = e.total_power_w if e.desired.mode in (Mode.CHARGE, Mode.DISCHARGE) else None
                via = e.source if e.desired.mode is Mode.CHARGE else ""
                key = (e.desired.mode.value, None if shared else e.desired.power_w, f"schedule {e.id}", shared or None, via)
            elif pays and paid_w and did in paid_w:
                key = (Mode.CHARGE.value, paid_w[did], "free electricity" if given else "paid to import", None, "grid")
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


def _asks(e: ScheduleEntry) -> tuple[Any, ...]:
    """What a schedule asks of a battery, to tell whether two ask for the same (#948)."""
    want = e.desired
    if want.mode not in (Mode.CHARGE, Mode.DISCHARGE):
        return (want.mode,)
    power = (None, e.total_power_w) if e.total_power_w else (want.power_w, None)
    return (want.mode, *power, *((want.target_soc, e.source) if want.mode is Mode.CHARGE else (want.reserve_soc,)))


def find_conflicts(
    schedules: list[ScheduleEntry], device_ids: list[str], start: datetime, hours: int = 48, step_min: int = 15,
    condition_ok: Callable[[str], bool] | None = None, away: bool = False,
    does: Callable[[str, ScheduleEntry], bool] | None = None,
) -> list[dict[str, Any]]:
    """Times where two enabled schedules tie for the top priority but ask for different things. `does`: as for preview();
    one the battery cannot do still clashes with one it can (the first of them wins, and may leave it alone)."""
    found: dict[tuple[Any, ...], dict[str, Any]] = {}
    for t, nxt in _steps(start, hours, step_min, _cuts(schedules, start, hours)):
        on = [e for e in schedules if e.on(t)]
        if len(on) < 2:
            continue
        for did in device_ids:
            hits = [
                e for e in on
                if (not e.device_ids or did in e.device_ids) and e.present(away)
                and (not e.condition_entity or condition_ok is None or condition_ok(e.condition_entity))
            ]
            if len(hits) < 2:
                continue
            top = max((e.priority, e.on_date is not None) for e in hits)
            tied = [e for e in hits if (e.priority, e.on_date is not None) == top]
            if len({_asks(e) if does is None or does(did, e) else None for e in tied}) > 1:
                ids = tuple(sorted(e.id for e in tied))
                key = (did, ids)
                if key in found and found[key]["end"] == t:
                    found[key]["end"] = nxt
                else:
                    found[(did, ids, t)] = {"device_id": did, "schedules": list(ids), "start": t, "end": nxt}
                    found[key] = found[(did, ids, t)]
    return sorted({id(v): v for v in found.values()}.values(), key=lambda c: c["start"])
