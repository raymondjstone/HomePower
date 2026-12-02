"""Local wall-clock times as real moments, across the clock changes."""
from __future__ import annotations

from datetime import date, datetime, time, timezone, tzinfo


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
