"""Run a big appliance at the cheapest time before a deadline (HA-free).

"Run the dishwasher (2 h) before 07:00": the cheapest run of that length that ends by the deadline is found from the
price slots, starting on a slot's edge (or now). HomePower switches the appliance on then and, if asked, off when the
run time is up. The coordinator does the switching; this only picks the time and keeps the runs."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from collections.abc import Callable
from datetime import datetime, time, timedelta, timezone
from typing import Any

from .rates import Slot

MAX_RUNS = 10
KEEP_DONE_H = 24
KEEP_DONE = 20              # finished runs at most: an automation may plan again every few minutes (#1278)
STOP_RETRY_H = 12           # a switch that will not go off is tried again (each minute) until this long after the deadline
ACTIVE = ("waiting", "running", "stopping")


@dataclass
class Run:
    id: str
    entity_id: str
    minutes: int
    by: str                 # ISO: the run must end by then
    start: str              # ISO: when it is switched on
    price: float | None     # average price over the run (main units per kWh)
    switch_off: bool = True
    state: str = "waiting"  # waiting | running | stopping (to be switched off: tried again until it goes) | done | failed
    note: str = ""

    def dump(self) -> dict[str, Any]:
        return asdict(self)


def run_price(known: list[Slot], start: datetime, minutes: int) -> float | None:
    """The average price of a run started then; None without prices for all of it."""
    t, run = start.astimezone(timezone.utc), timedelta(minutes=minutes)
    end, cost, covered = t + run, 0.0, timedelta()
    for s in known:
        a, b = max(s.start, t), min(s.end, end)
        if b > a:
            cost += s.price * (b - a).total_seconds()
            covered += b - a
    return cost / run.total_seconds() if covered >= run - timedelta(seconds=1) else None


def cheapest_start(slots: list[Slot], now: datetime, by: datetime, minutes: int) -> tuple[datetime, float | None]:
    """The start (now, or a slot's edge) of the cheapest `minutes`-long run ending by `by`, and its average price. With no
    prices for part of a run that run is not considered; with no prices at all, now. Worked out in real time (UTC): on the
    night the clocks change a 2-hour run is still 2 hours."""
    tz, now, by = now.tzinfo, now.astimezone(timezone.utc), by.astimezone(timezone.utc)
    run = timedelta(minutes=minutes)
    if by - now < run:
        raise ValueError("there is not enough time before the deadline for the whole run")
    known = sorted((Slot(s.start.astimezone(timezone.utc), s.end.astimezone(timezone.utc), s.price) for s in slots
                    if s.end > now and s.start < by), key=lambda s: s.start)
    # the cost changes in a straight line between the points where the run's start or its end crosses a slot's edge, so its
    # lowest is at one of them: starting on an edge, or ending on one (or at the deadline) (#325)
    edges = {s.start for s in known} | {s.end - run for s in known} | {by - run}
    starts = sorted({now} | {t for t in edges if now < t <= by - run})
    best: tuple[float, datetime] | None = None
    for t in starts:
        avg = run_price(known, t, minutes)
        if avg is not None and (best is None or avg < best[0] - 1e-9):
            best = (avg, t)
    if best is None:
        return now.astimezone(tz), None
    return best[1].astimezone(tz), round(best[0], 4)


def cheap_slots(now: datetime, by: datetime, cheap: Callable[[time], bool]) -> list[Slot]:
    """Stretches (at most half an hour) from now to `by` priced 0 in the cheap-rate hours and 1 outside them: with no prices, the cheapest run is
    then the earliest one that lies in the cheap hours (or as much in them as it can). Stepped in real time (UTC), each
    judged by the local clock: the hour the clocks skip has no slot, the hour they repeat has two. Cheap hours may begin off the
    half-hour (00:45): a half-hour is cut where they do (#721)."""
    tz, out, t, by = now.tzinfo, [], now.astimezone(timezone.utc), by.astimezone(timezone.utc)
    while t < by:
        end = min(by, t.replace(minute=(t.minute // 30) * 30, second=0, microsecond=0) + timedelta(minutes=30))
        while t < end:
            local = t.astimezone(tz)
            is_cheap = cheap(local.time())
            cut = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
            while cut < end and cheap(cut.astimezone(tz).time()) == is_cheap:
                cut += timedelta(minutes=1)
            t = min(cut, end)
            out.append(Slot(local, t.astimezone(tz), 0.0 if is_cheap else 1.0))
    return out


def load(raw: Any) -> dict[str, Run]:
    out: dict[str, Run] = {}
    for rid, r in (raw.items() if isinstance(raw, dict) else ()):
        try:
            run = Run(**{k: r[k] for k in r if k in Run.__dataclass_fields__})
            # times with their zone (one without would fail every comparison with now, every cycle), a whole number of
            # minutes, and a price that is a number or none: anything else is a damaged save, dropped
            aware = all(datetime.fromisoformat(x).tzinfo is not None for x in (run.start, run.by))
            price_ok = run.price is None or (isinstance(run.price, (int, float)) and not isinstance(run.price, bool)
                                             and abs(run.price) < float("inf"))
            if (run.id == rid and aware and price_ok and isinstance(run.entity_id, str) and isinstance(run.minutes, int)
                    and not isinstance(run.minutes, bool) and run.minutes > 0 and isinstance(run.note, str)
                    and run.state in (*ACTIVE, "done", "failed")):
                out[rid] = run
        except (TypeError, ValueError, KeyError):
            continue
    return out


def due(run: Run, now: datetime) -> str | None:
    """What to do now: "on", "off", "finish" (its time is up and it is left on), "missed" (it can no longer finish by its
    deadline: Home Assistant was not running when it was due), "give_up" (it would not switch off, long past its deadline)
    or None."""
    utc = timezone.utc          # real time: on the night the clocks change a run is still as long as it says
    now, start = now.astimezone(utc), datetime.fromisoformat(run.start).astimezone(utc)
    if run.state == "stopping":
        return "give_up" if now > datetime.fromisoformat(run.by).astimezone(utc) + timedelta(hours=STOP_RETRY_H) else "off"
    if run.state == "waiting" and now + timedelta(minutes=run.minutes) > datetime.fromisoformat(run.by).astimezone(utc) + timedelta(minutes=10):
        return "missed"
    if run.state == "waiting" and now >= start:
        return "on"
    if run.state == "running" and now >= start + timedelta(minutes=run.minutes):
        return "off" if run.switch_off else "finish"         # left on: the run is over, the switch is not touched
    return None


def started(run: Run, now: datetime) -> None:
    """Switched on: its length counts from now. A run switched on late (Home Assistant was not running at its start) still
    runs its whole length rather than being switched off at the planned start plus its length."""
    if now.astimezone(timezone.utc) > datetime.fromisoformat(run.start).astimezone(timezone.utc):
        run.start = now.isoformat()
    run.state = "running"


def prune(runs: dict[str, Run], now: datetime) -> None:
    """Finished runs are kept a day, the newest of them, so the panel can still show them."""
    over = [k for k, r in runs.items() if r.state in ("done", "failed")]
    for rid in [k for n, k in enumerate(over, 1) if n <= len(over) - KEEP_DONE or now - datetime.fromisoformat(runs[k].by) > timedelta(hours=KEEP_DONE_H)]:
        del runs[rid]
