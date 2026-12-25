"""Local wall-clock times as real moments, across the clock changes."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any


def later(t: datetime, delta: timedelta) -> datetime:
    """`delta` of real time after `t`, in t's own time zone. (t + delta adds it on the wall clock: an hour out when the clocks
    change in between, so an hour's override could last none or two.)"""
    return (t.astimezone(timezone.utc) + delta).astimezone(t.tzinfo) if t.tzinfo is not None else t + delta


def since(now: datetime, t: time) -> float:
    """Seconds of real time since the local clock read `t` today (negative before then). A time the clocks skip counts from
    the jump: a daily 01:30 on the spring-forward night is due at 02:00, not missed."""
    then = local_at(now.date(), t, now.tzinfo)
    if now.tzinfo is None:
        return (now - then).total_seconds()
    return (now.astimezone(timezone.utc) - then.astimezone(timezone.utc)).total_seconds()


def local_at(d: date, t: time, tz: tzinfo | None) -> datetime:
    """The moment the local clock first reads `t` (or later) on `d`.

    Normally just `t` on `d`. When the clocks go forward past `t` (01:30 in the UK on the spring-forward night) that time never
    happens: the answer is the jump itself (02:00 BST), not `t` read at the old offset (which is an hour after the jump)."""
    cand = datetime.combine(d, t, tzinfo=tz)
    if tz is None:
        return cand
    wall = cand.replace(tzinfo=None)
    if cand.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) == wall:
        return cand                                       # the time exists (an ambiguous autumn time: its first occurrence)
    # in the skipped hour: the jump lies between `t` read at the new offset and at the old one; find it to the second
    a, b = sorted(int(cand.replace(fold=f).timestamp()) for f in (0, 1))
    lo, hi = a - 1, b                                      # the clock reads before `t` at lo, at or after it at hi
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if datetime.fromtimestamp(mid, timezone.utc).astimezone(tz).replace(tzinfo=None) >= wall:
            hi = mid
        else:
            lo = mid
    return datetime.fromtimestamp(hi, timezone.utc).astimezone(tz)

def message_due(state: dict[str, Any], key: str, period: str, days_in: int, at_time: bool, late_days: int) -> bool:
    """Is the message of this week, month or year (`period`) to be sent now? Once each, on its first day (days_in 0) from its
    time on, or up to `late_days` later when Home Assistant was off that day (#841). `state[key]` keeps the last period done.
    With none kept it was only just turned on: nothing is sent late for a day before that."""
    last = state.get(key)
    if not at_time or str(last) == period:
        return False
    state[key] = period
    return days_in == 0 or (last is not None and days_in <= late_days)
