"""Periods of a battery's readings marked as bad data (Settings > Bad data, #285): a battery that was faulty or misread for a
while would otherwise drag its round-trip efficiency, measured capacity, health baseline and daily losses for weeks.

Typed one per line, `<battery name or id>: <start> to <end>  # an optional note`, each time `YYYY-MM-DD` or
`YYYY-MM-DD HH:MM` (a start without a time is the start of its day, an end without one the end of its day). The figures are
left out when they are shown, not deleted: taking a line away brings them back. HA-free."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

_LINE = re.compile(r"^\s*(?P<who>[^:]+?)\s*:\s*(?P<a>\d{4}-\d{2}-\d{2}(?:[ T]\d{1,2}:\d{2})?)\s*(?:to|-|–)\s*"
                   r"(?P<b>\d{4}-\d{2}-\d{2}(?:[ T]\d{1,2}:\d{2})?)\s*(?:#\s*(?P<note>.*))?$", re.IGNORECASE)
MAX_LINES = 50


@dataclass(frozen=True)
class Period:
    who: str            # the battery's name or id, as typed
    start: datetime     # local, naive
    end: datetime       # local, naive, after start
    note: str = ""


def _when(text: str, end: bool) -> datetime:
    text = text.strip().replace("T", " ")
    if " " in text:
        d, t = text.split(" ", 1)
        h, m = (int(x) for x in t.split(":"))
        return datetime.combine(date.fromisoformat(d), time(h, m))
    day = datetime.combine(date.fromisoformat(text), time())
    return day + timedelta(days=1) if end else day


def parse(text: str) -> list[Period]:
    """The typed lines as periods; ValueError (in plain words) for a line that cannot be read."""
    out: list[Period] = []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if m is None:
            raise ValueError(f"bad data, line {n}: write it as 'battery: 2026-11-20 to 2026-12-03 13:00'")
        try:
            a, b = _when(m["a"], False), _when(m["b"], True)
        except (ValueError, OverflowError) as err:          # (OverflowError: an end on 9999-12-31 runs to the next day)
            raise ValueError(f"bad data, line {n}: {err}") from err
        if b <= a:
            raise ValueError(f"bad data, line {n}: the end must come after the start")
        out.append(Period(m["who"].strip(), a, b, (m["note"] or "").strip()))
    if len(out) > MAX_LINES:
        raise ValueError(f"bad data: at most {MAX_LINES} periods")
    return out


class BadData:
    """The periods, matched to batteries: asked whether a battery's day or week touches one."""

    def __init__(self, periods: list[Period] | None = None, names: dict[str, str] | None = None) -> None:
        """`names`: device id -> name. A period names a battery by its id or its name (any case)."""
        self.by_did: dict[str, list[Period]] = {}
        self.unmatched: list[str] = []
        lookup = {k.lower(): k for k in (names or {})}
        lookup.update({v.lower(): k for k, v in (names or {}).items() if v})
        for p in periods or []:
            did = lookup.get(p.who.lower())
            if did is None:
                self.unmatched.append(p.who)
            else:
                self.by_did.setdefault(did, []).append(p)

    def __bool__(self) -> bool:
        return bool(self.by_did)

    def touches(self, did: str, start: datetime, end: datetime) -> bool:
        """Does any of the battery's periods overlap [start, end)? (naive local times)"""
        return any(p.start < end and start < p.end for p in self.by_did.get(did, ()))

    def day(self, did: str, day: str) -> bool:
        """Does the period touch that day (YYYY-MM-DD)?"""
        try:
            d = datetime.combine(date.fromisoformat(day), time())
        except ValueError:
            return False
        return self.touches(did, d, d + timedelta(days=1))

    def week(self, did: str, week: str) -> bool:
        """... that ISO week ('2026-W48')?"""
        try:
            y, w = week.split("-W")
            d = datetime.combine(date.fromisocalendar(int(y), int(w), 1), time())
        except ValueError:
            return False
        return self.touches(did, d, d + timedelta(days=7))

    def view(self, names: dict[str, str]) -> dict[str, Any]:
        """For the panel: each battery's periods, and what did not match a battery."""
        return {"periods": {did: [{"start": p.start.isoformat(timespec="minutes"), "end": p.end.isoformat(timespec="minutes"),
                                   "note": p.note, "name": names.get(did, did)} for p in ps] for did, ps in self.by_did.items()},
                "unmatched": list(self.unmatched)}


NONE = BadData()
