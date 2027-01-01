"""Periods of a battery's readings marked as bad data (Settings > Bad data, #285): a battery that was faulty or misread for a
while would otherwise drag its round-trip efficiency, measured capacity, health baseline and daily losses for weeks.

Typed one per line, `<battery name or id>: <start> to <end>  # an optional note`, each a day-month-year date (20-11-2026,
20/11/2026, 20.11.2026), with a time if wanted (20-11-2026 13:00); a year-first date (2026-11-20, as lines were first
written) reads too. A start without a time is the start of its day, an end without one the end of its day. The figures are
left out when they are shown, not deleted: taking a line away brings them back. HA-free."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

_D = r"(?:\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{4}-\d{1,2}-\d{1,2})(?:[ T]\d{1,2}[:.]\d{2})?"
_LINE = re.compile(rf"^\s*(?P<who>[^:\s][^:]*?)\s*:\s*(?P<a>{_D})\s*(?:to|-|–)\s*(?P<b>{_D})\s*(?:#\s*(?P<note>.*))?$", re.IGNORECASE)
_DMY = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
EXAMPLE = "battery: 20-11-2026 to 03-12-2026 13:00"
MAX_LINES = 50


@dataclass(frozen=True)
class Period:
    who: str            # the battery's name or id, as typed
    start: datetime     # local, naive
    end: datetime       # local, naive, after start
    note: str = ""


def _day(text: str) -> date:
    if (m := _DMY.match(text)) is not None:
        d, mo, y = int(m[1]), int(m[2]), int(m[3])
    else:
        y, mo, d = (int(x) for x in text.split("-"))
    try:
        return date(y, mo, d)
    except ValueError:
        us = 1 <= d <= 12 < mo <= 31 and m is not None          # 11-20-2026: the month first
        raise ValueError(f"'{text}' is not a real date: write it as 20-11-2026 (day, month, year)"
                         + (", the day first" if us else "")) from None


def _when(text: str, end: bool) -> datetime:
    text = text.strip().replace("T", " ")
    if " " in text:
        d, t = text.split(" ", 1)
        h, m = (int(x) for x in t.replace(".", ":").split(":"))
        try:
            return datetime.combine(_day(d), time(h, m))
        except ValueError as err:
            if "date" in str(err):
                raise
            raise ValueError(f"'{t}' is not a time of day (13:00)") from None
    day = datetime.combine(_day(text), time())
    return day + timedelta(days=1) if end else day


def parse(text: str) -> list[Period]:
    """The typed lines as periods; ValueError (in plain words) for a line that cannot be read."""
    out: list[Period] = []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if m is None:
            raise ValueError(f"bad data, line {n}: write it as '{EXAMPLE}' (dates day-month-year, the year in full)")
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


def same_name(a: Any, b: Any) -> bool:
    """Two batteries' names that read the same (any case)."""
    return bool(str(a or "").strip()) and str(a).strip().lower() == str(b or "").strip().lower()


def who_is(who: str, names: dict[str, str]) -> str | None:
    """The battery (device id) a line by battery names (`names`: device id -> name): its id or its name, any case; else the
    one battery whose name has it as whole words ("X1" for "Anker X1") (#566). None: no battery, or more than one (two of
    the same name are told apart by their ids, #1326)."""
    typed = who.strip().lower()
    if not typed:
        return None
    called = [k for k, v in names.items() if same_name(v, typed)]
    if len(called) == 1:
        return called[0]
    by_id = next((k for k in names if k.lower() == typed), None)
    if by_id is not None or called:
        return by_id
    part = re.compile(rf"(?<!\w){re.escape(typed)}(?!\w)")
    found = [k for k, v in names.items() if v and part.search(v.lower())]
    return found[0] if len(found) == 1 else None


class BadData:
    """The periods, matched to batteries: asked whether a battery's day or week touches one."""

    def __init__(self, periods: list[Period] | None = None, names: dict[str, str] | None = None) -> None:
        """`names`: device id -> name. A period names a battery by its id or its name (any case), or part of its name (who_is)."""
        self.by_did: dict[str, list[Period]] = {}
        self.unmatched: list[str] = []
        for p in periods or []:
            did = who_is(p.who, names or {})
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
        if did not in self.by_did:           # nothing marked for it, as nearly always (asked for every week kept, each cycle)
            return False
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
