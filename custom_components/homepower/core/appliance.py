"""Run a big appliance at the cheapest time before a deadline (HA-free).

"Run the dishwasher (2 h) before 07:00": the cheapest run of that length that ends by the deadline is found from the
price slots, starting on a slot's edge (or now). HomePower switches the appliance on then and, if asked, off when the
run time is up. The coordinator does the switching; this only picks the time and keeps the runs."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any

from .rates import Slot

MAX_RUNS = 10
KEEP_DONE_H = 24


@dataclass
class Run:
    id: str
    entity_id: str
    minutes: int
    by: str                 # ISO: the run must end by then
    start: str              # ISO: when it is switched on
    price: float | None     # average price over the run (main units per kWh)
    switch_off: bool = True
    state: str = "waiting"  # waiting | running | done | failed
    note: str = ""

    def dump(self) -> dict[str, Any]:
        return asdict(self)


def cheapest_start(slots: list[Slot], now: datetime, by: datetime, minutes: int) -> tuple[datetime, float | None]:
    """The start (now, or a slot's edge) of the cheapest `minutes`-long run ending by `by`, and its average price. With no
    prices for part of a run that run is not considered; with no prices at all, now."""
    run = timedelta(minutes=minutes)
    if by - now < run:
        raise ValueError("there is not enough time before the deadline for the whole run")
    known = sorted((s for s in slots if s.end > now and s.start < by), key=lambda s: s.start)
    starts = sorted({now} | {s.start for s in known if now < s.start <= by - run})
    best: tuple[float, datetime] | None = None
    for t in starts:
        end, cost, covered = t + run, 0.0, timedelta()
        for s in known:
            a, b = max(s.start, t), min(s.end, end)
            if b > a:
                cost += s.price * (b - a).total_seconds()
                covered += b - a
        if covered >= run - timedelta(seconds=1):
            avg = cost / run.total_seconds()
            if best is None or avg < best[0] - 1e-9:
                best = (avg, t)
    if best is None:
        return now, None
    return best[1], round(best[0], 4)


def cheap_slots(now: datetime, by: datetime, cheap: Callable[[time], bool]) -> list[Slot]:
    """Half-hours from now to `by` priced 0 in the cheap-rate hours and 1 outside them: with no prices, the cheapest run is
    then the earliest one that lies in the cheap hours (or as much in them as it can)."""
    out, t = [], now
    while t < by:
        end = min(by, t.replace(minute=(t.minute // 30) * 30, second=0, microsecond=0) + timedelta(minutes=30))
        out.append(Slot(t, end, 0.0 if cheap(t.timetz().replace(tzinfo=None)) else 1.0))
        t = end
    return out


def load(raw: Any) -> dict[str, Run]:
    out: dict[str, Run] = {}
    for rid, r in (raw.items() if isinstance(raw, dict) else ()):
        try:
            run = Run(**{k: r[k] for k in r if k in Run.__dataclass_fields__})
            datetime.fromisoformat(run.start), datetime.fromisoformat(run.by)
            if run.id == rid and isinstance(run.minutes, int) and run.state in ("waiting", "running", "done", "failed"):
                out[rid] = run
        except (TypeError, ValueError, KeyError):
            continue
    return out


def due(run: Run, now: datetime) -> str | None:
    """What to do now: "on", "off", "finish" (its time is up and it is left on), "missed" (it can no longer finish by its
    deadline: Home Assistant was not running when it was due) or None."""
    start = datetime.fromisoformat(run.start)
    if run.state == "waiting" and now + timedelta(minutes=run.minutes) > datetime.fromisoformat(run.by) + timedelta(minutes=10):
        return "missed"
    if run.state == "waiting" and now >= start:
        return "on"
    if run.state == "running" and now >= start + timedelta(minutes=run.minutes):
        return "off" if run.switch_off else "finish"         # left on: the run is over, the switch is not touched
    return None


def prune(runs: dict[str, Run], now: datetime) -> None:
    """Finished runs are kept a day, so the panel can still show them."""
    for rid in [k for k, r in runs.items() if r.state in ("done", "failed") and now - datetime.fromisoformat(r.by) > timedelta(hours=KEEP_DONE_H)]:
        del runs[rid]
