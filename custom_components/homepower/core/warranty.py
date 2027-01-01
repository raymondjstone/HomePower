"""Battery warranty tracker (Settings > Warranty, #291): how much of each warranty limit is used, and when it would be
reached at the last 30 days' rate. HA-free.

Typed one battery per line: `<battery name or id>: from 15-01-2026, 10 years, 6000 cycles, 30 MWh` (any of the three
limits; at least one). Dates are day-month-year (15-01-2026, 15/01/2026, 15.1.2026); a year-first date (2026-01-15, as lines
were first written) reads too. Typed loosely: `6,000 cycles` (or `6.000`), `10 yrs`, `10-year warranty`, `30000 kWh`, `7,5 years`, `70%` (the capacity it
keeps, not checked), commas or none between the parts. A line starting `#` is a note: HomePower writes one for each battery
(SAMPLE_TERMS from the day it was added) for the user to put right and switch on by taking the `#` away. Cycles are equivalent full cycles (energy out over the usable capacity); the energy is what came
out of the battery (the throughput warranties count). From the battery's own lifetime counter where it reports one, else
HomePower's own count, which starts when HomePower first saw it."""
from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .energy import finite, is_day

_HEAD = re.compile(r"^\s*(?P<who>[^:#\s][^:]*?)\s*:\s*(?P<rest>.*)$")
_THOUSANDS = re.compile(r"(?<![\d.,/-])(\d{1,3})((?:,\d{3})+)(?![\d,])")
# a point for the thousands (6.000 cycles, 30.000 kWh; #1245): not of MWh or years, whose three digits after it can be a fraction
_POINTS = re.compile(r"(?<![\d.,/-])([1-9]\d{0,2})((?:\.\d{3})+)(?=\s*-?\s*(?:cycles?|kwh)\b)", re.IGNORECASE)
# a decimal comma (7,5 years; #1084): one or two digits after it (three are thousands), and not a date's year before a term
_COMMA = re.compile(r"(?<![\d.,/-])(\d{1,3}),(\d{1,2})(?=\s*-?\s*(?:years?|yrs?|mwh|kwh|%))", re.IGNORECASE)
_DMY = re.compile(r"(?<![\d.])(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?![\d])")
_YMD = re.compile(r"(?<![\d.])(\d{4})-(\d{1,2})-(\d{1,2})(?![\d])")
_TERM = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*-?\s*(years?|yrs?|cycles?|mwh|kwh)\b", re.IGNORECASE)
_PCT = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*%")
# words a warranty is often written with, that say nothing more than the figures do
_FILLER = frozenset("""warranty warranted guarantee guaranteed and or whichever first comes come sooner earlier of the a at
least to capacity retained remaining kept keeps left min minimum throughput total energy out full equivalent with from since
start started starting starts bought purchased installed on""".split())
DATE_HELP = "15-01-2026 (day, month, year)"
_DATEISH = re.compile(r"\d{1,4}[-/.]\d{1,2}(?:[-/.]\d{1,4})?")
EXAMPLE = "battery: from 15-01-2026, 10 years, 6000 cycles, 30 MWh"
SAMPLE_TERMS = "10 years, 6000 cycles"
RATE_DAYS = 30          # the rate a limit is projected at: energy out over this many days
KEEP_DAYS = 60
MAX_LINES = 30


@dataclass(frozen=True)
class Terms:
    who: str
    start: date | None = None
    years: float | None = None
    cycles: float | None = None
    mwh: float | None = None


def _date(n: int, text: str, y: int, m: int, d: int) -> date:
    try:
        out = date(y, m, d)
    except ValueError:
        us = 1 <= d <= 12 < m <= 31          # 01-15-2026: the month first
        raise ValueError(f"warranty, line {n}: '{text}' is not a real date: write it as {DATE_HELP}"
                         + (", the day first" if us else "")) from None
    if not 1990 <= out.year <= 2100:
        raise ValueError(f"warranty, line {n}: '{text}' is not a date a warranty started on")
    return out


def _line(n: int, line: str) -> Terms:
    m = _HEAD.match(line)
    if m is None:
        raise ValueError(f"warranty, line {n}: start it with the battery's name and a colon: '{EXAMPLE}'")
    rest = _THOUSANDS.sub(lambda x: x[1] + x[2].replace(",", ""), m["rest"])     # 6,000 cycles
    rest = _POINTS.sub(lambda x: x[1] + x[2].replace(".", ""), rest)
    rest = _COMMA.sub(r"\1.\2", rest)
    kw: dict[str, Any] = {}
    dates = [(x.span(), x[0], int(x[3]), int(x[2]), int(x[1])) for x in _DMY.finditer(rest)]
    dates += [(x.span(), x[0], int(x[1]), int(x[2]), int(x[3])) for x in _YMD.finditer(rest)]
    if len(dates) > 1:
        raise ValueError(f"warranty, line {n}: one start date only ({', '.join(d[1] for d in dates)})")
    spans: list[tuple[int, int]] = []
    for span, text, y, mo, d in dates:
        kw["start"] = _date(n, text, y, mo, d)
        spans.append(span)
    for t in _TERM.finditer(rest):
        v, unit = float(t[1]), t[2].lower()
        key = "years" if unit.startswith("y") else "cycles" if unit.startswith("c") else "mwh"
        if key in kw:
            raise ValueError(f"warranty, line {n}: '{t[0]}' gives the {key if key != 'mwh' else 'energy'} a second time")
        if v <= 0:
            raise ValueError(f"warranty, line {n}: '{t[0]}' must be more than 0")
        if key == "years" and v > 100:
            raise ValueError(f"warranty, line {n}: '{t[0]}' is longer than any warranty (100 years at most)")
        kw[key] = v / 1000 if unit == "kwh" else v
        spans.append(t.span())
    spans += [p.span() for p in _PCT.finditer(rest)]
    left = "".join(" " if any(a <= i < b for a, b in spans) else c for i, c in enumerate(rest))
    if (odd := _DATEISH.search(left)) is not None:
        raise ValueError(f"warranty, line {n}: '{odd[0]}' is not a date: write it as {DATE_HELP}, the year in full")
    junk = [w for w in re.findall(r"[^\s,;.:()&+/-]+", left) if w.lower() not in _FILLER]
    if junk:
        bad = " ".join(junk)[:40]
        raise ValueError(f"warranty, line {n}: '{bad}' is not understood: give 'from <date>', 'N years', 'N cycles' or 'N MWh'"
                         f" ({EXAMPLE})")
    if not any(k in kw for k in ("years", "cycles", "mwh")):
        raise ValueError(f"warranty, line {n}: give at least one of years, cycles or MWh ({EXAMPLE})")
    if "years" in kw and "start" not in kw:
        raise ValueError(f"warranty, line {n}: years need the date it started: 'from {DATE_HELP}'")
    return Terms(m["who"].strip(), **kw)


def parse(text: str) -> list[Terms]:
    out: list[Terms] = []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        out.append(_line(n, line))
    if len(out) > MAX_LINES:
        raise ValueError(f"warranty: at most {MAX_LINES} lines")
    return out


def line_who(line: str) -> str | None:
    """The battery a line (a note starting `#` too) is for, lower case; None for a line with no battery."""
    m = _HEAD.match(line.lstrip().lstrip("#"))
    return m["who"].strip().lower() if m else None


def sample_line(who: str, start: date) -> str:
    """The note written for a battery when it is added: `#` keeps it off until the user puts it right."""
    return f"# {who}: from {start:%d-%m-%Y}, {SAMPLE_TERMS}"


def has_line(text: str, names: set[str]) -> bool:
    """Whether a line (or a note) is there already for a battery called any of these (lower case)."""
    return any(line_who(x) in names for x in str(text or "").splitlines())


def renamed(text: str, old: str, new: str, also: Callable[[str], bool] | None = None) -> str:
    """The lines (notes too) for a battery that was renamed, under its new name; `also`: a line naming it another way (part
    of its old name, #566) follows too."""
    out = []
    for x in str(text or "").splitlines():
        m = _HEAD.match(x.lstrip().lstrip("#"))
        if m and (m["who"].strip().lower() == old.lower() or (also is not None and also(m["who"].strip()))):
            pre = x[: len(x) - len(x.lstrip())] + ("# " if x.lstrip().startswith("#") else "")
            x = f"{pre}{new}: {m['rest']}"
        out.append(x)
    return "\n".join(out)


_YEAR_FIRST = re.compile(r"(?<![\d\-/.])(\d{4})-(\d{1,2})-(\d{1,2})(?![\d\-/.])")


def day_first(text: str) -> str:
    """Year-first dates (2026-11-01, as saved before dates were typed day first) written day first, 01-11-2026: a box of
    lines by battery (warranty, bad data) then reads the way it is typed. Only real dates change; the rest stays as it is."""
    def one(m: re.Match[str]) -> str:
        try:
            return f"{date(int(m[1]), int(m[2]), int(m[3])):%d-%m-%Y}"
        except ValueError:
            return m[0]
    return _YEAR_FIRST.sub(one, text)


def without_samples(text: str, names: set[str]) -> str:
    """The notes (lines starting `#`) for a battery that was removed taken out; lines in use stay (they say it is gone)."""
    return "\n".join(x for x in str(text or "").splitlines() if not (x.lstrip().startswith("#") and line_who(x) in names))


class OutLog:
    """Each battery's lifetime energy out (kWh) at the end of each day, for the rate a limit is projected at."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, float]] = {}
        for day, devs in (data or {}).items() if isinstance(data, dict) else ():
            if is_day(day) and isinstance(devs, dict):
                self.days[day] = {str(k): finite(v) for k, v in devs.items() if finite(v, -1.0) >= 0}

    def dump(self) -> dict[str, Any]:
        return self.days

    def forget(self, did: str) -> None:
        for d in self.days.values():
            d.pop(did, None)

    def add(self, day: str, did: str, out_kwh: float | None) -> None:
        if out_kwh is None or out_kwh < 0:
            return
        if out_kwh == 0 and any(d.get(did) for d in self.days.values()):
            return              # a lifetime counter does not go back to nothing: a misread, which would inflate the rate (#734)
        self.days.setdefault(day, {})[did] = out_kwh
        for old in sorted(self.days)[:-KEEP_DAYS]:
            del self.days[old]

    def rate(self, did: str, today: str) -> float | None:
        """kWh out a day over (up to) the last RATE_DAYS days; None with under a week recorded or a counter that went back."""
        rows = [(d, v[did]) for d, v in sorted(self.days.items()) if did in v and d <= today]
        if len(rows) < 2:
            return None
        first = next(((d, v) for d, v in rows if date.fromisoformat(d) >= date.fromisoformat(rows[-1][0]) - timedelta(days=RATE_DAYS)), rows[0])
        days = (date.fromisoformat(rows[-1][0]) - date.fromisoformat(first[0])).days
        if days < 7 or rows[-1][1] < first[1]:
            return None
        return (rows[-1][1] - first[1]) / days


def _add_months(d: date, months: int) -> date | None:
    """The same day `months` later (the last day of a shorter month: 29-02 a year on is 28-02); None past the year 9999."""
    y, m = divmod(d.month - 1 + months, 12)
    year = d.year + y
    if year > 9999:
        return None
    return date(year, m + 1, min(d.day, calendar.monthrange(year, m + 1)[1]))


def status(t: Terms, today: date, out_kwh: float | None, capacity_wh: float, rate_kwh_day: float | None) -> list[dict[str, Any]]:
    """Each limit: what it is, how much is used (%), and the date it would be reached (None: not known / not at this rate);
    for an energy limit also whether it has been already: when is not known then (#1032)."""
    rows: list[dict[str, Any]] = []
    if t.years is not None and t.start is not None:
        # by the calendar, as a warranty runs: 10 years from 27-11-2026 end on 27-11-2036 (365.25-day years ended a day early
        # over three leap days); part of a year in whole months
        end = _add_months(t.start, round(t.years * 12))
        days = (end - t.start).days if end is not None else round(t.years * 365.25)
        used = (today - t.start).days / max(1, days)
        rows.append({"kind": "years", "limit": t.years, "used_pct": round(100 * max(0.0, used), 1),
                     "reached": None if end is None else end.isoformat()})

    def by_energy(kind: str, limit_kwh: float, limit: float) -> None:
        if out_kwh is None:
            rows.append({"kind": kind, "limit": limit, "used_pct": None, "reached": None})
            return
        left = limit_kwh - out_kwh
        reached = (today if left <= 0 else today + timedelta(days=round(left / rate_kwh_day))
                   if rate_kwh_day and rate_kwh_day > 0 and left / rate_kwh_day < 365 * 100 else None)
        rows.append({"kind": kind, "limit": limit, "used_pct": round(100 * out_kwh / limit_kwh, 1),
                     "reached": None if reached is None else reached.isoformat(), "passed": left <= 0})

    if t.cycles is not None and capacity_wh > 0:
        by_energy("cycles", t.cycles * capacity_wh / 1000, t.cycles)
    if t.mwh is not None:
        by_energy("mwh", t.mwh * 1000, t.mwh)
    return rows
