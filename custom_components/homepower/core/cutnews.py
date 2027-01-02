"""What the user is told of the power cuts listed for their postcode (#1439), when a planned one or a weather warning has the
batteries get ready (#1440), and what a long power cut may be worth (#1444). HA-free."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

from .powercuts import Cut

KEY = "event_powercut_"      # (a message's key, core/routes.py)
MOVED_S = 1800.0             # a start or an end that moves by less than this is not said again
PLANNED_H = 8                # how long planned work is taken to last where the list does not say
MOST_H = 24                  # ... and at most: an end days later is the job's, not the power cut's
FIELDS = ("ref", "planned", "start", "fix")
type Told = dict[str, Any]
type Span = tuple[datetime, datetime, str]


def _at(v: Any, tz: tzinfo) -> datetime | None:
    """A time from the list; a bare day is its midnight at home."""
    try:
        t = datetime.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None
    return None if t is None else t if t.tzinfo is not None else t.replace(tzinfo=tz)


def _dated(v: Any) -> bool:
    return isinstance(v, str) and len(v) == 10


def span(c: Told, tz: tzinfo) -> tuple[datetime, datetime] | None:
    """When a planned cut is to begin and end; None without a beginning."""
    a, b = _at(c["start"], tz), _at(c["fix"], tz)
    if a is None:
        return None
    if b is None or b <= a:
        b = a + timedelta(hours=MOST_H if _dated(c["start"]) else PLANNED_H)
    return a, min(b, a + timedelta(hours=MOST_H))


def planned(cuts: list[Cut], tz: tzinfo) -> list[Span]:
    """The planned cuts among the home's, as the batteries get ready for them."""
    return [(*s, "") for c in cuts if c["planned"] and (s := span(c, tz)) is not None]


def _say(v: Any, tz: tzinfo) -> str:
    t = _at(v, tz)
    if t is None:
        return ""
    return f"{t:%d-%m-%Y}" if _dated(v) else f"{t.astimezone(tz):%H:%M on %d-%m-%Y}"


def _text(c: Told, tz: tzinfo, who: str) -> str:
    start, fix = _say(c["start"], tz), _say(c["fix"], tz)
    if c["planned"]:
        return (f"Planned power cut for your postcode{f', from {start}' if start else ''}{f', power back by {fix}' if fix else ''}. "
                f"(Listed by {who}.)")
    return f"Power cut listed for your postcode. {f'The power is expected back at {fix}.' if fix else 'No time is given yet for the power to be back.'} (Listed by {who}.)"


def _moved(was: Any, new: Any, tz: tzinfo) -> bool:
    a, b = _at(was, tz), _at(new, tz)
    if a is None or b is None:
        return (a is None) != (b is None)
    return _dated(was) != _dated(new) or abs((a - b).total_seconds()) >= MOVED_S


def _key(c: Told, told: dict[str, Told]) -> str:
    tag, k = hashlib.sha1(f"{c['ref']}|{c['planned']}|{'' if c['ref'] else c['start']}".encode(), usedforsecurity=False).hexdigest()[:10], 1
    while (key := f"{KEY}{tag}{f'_{k}' if k > 1 else ''}") in told:
        k += 1
    return key


@dataclass
class News:
    say: list[tuple[str, str, bool]] = field(default_factory=list)      # (key, text, raised)
    standing: list[tuple[str, str]] = field(default_factory=list)       # told before, and nothing new
    log: list[str] = field(default_factory=list)


def _same(was: Told, c: Told, tz: tzinfo) -> bool:
    """Is it the cut told of before? By its reference; without one, by being the same kind at about the same time."""
    if was["ref"] or c["ref"]:
        return bool(was["ref"] == c["ref"])
    return bool(was["planned"] == c["planned"]) and not (c["planned"] and _moved(was["start"], c["start"], tz))


def follow(told: dict[str, Told], mine: list[Cut], who: str, now: datetime, tz: tzinfo) -> News:
    """What to say of the cuts listed for the postcode (`mine`, of a list just read), given what the user was told: `told` is
    brought up to date. A new one; one whose hours have changed, or that was planned and is now a fault; and one that is gone."""
    news, seen = News(), set[str]()
    rows = [{k: cut[k] for k in FIELDS} for cut in mine]
    # several entries may share a reference (work over more days): the ones that have not changed are matched first (#1447)
    as_told: dict[int, str] = {}
    for i, c in enumerate(rows):
        key = next((k for k, was in told.items() if k not in as_told.values() and was["planned"] == c["planned"] and _same(was, c, tz)
                    and not _moved(was["start"], c["start"], tz) and not _moved(was["fix"], c["fix"], tz)), None)
        if key is not None:
            as_told[i] = key
    for i, c in enumerate(rows):
        at = span(c, tz)
        if c["planned"] and at is not None and at[1] <= now:
            continue                                 # (work that should be over, and is still listed)
        key = as_told.get(i) or next((k for k, was in told.items() if k not in seen and k not in as_told.values() and _same(was, c, tz)), None)
        text = _text(c, tz, who)
        if key is None:
            key = _key(c, told)
            told[key] = c
            news.say.append((key, text, True))
            news.log.append("Planned power cut listed for the postcode" if c["planned"] else "Power cut listed for the postcode")
        else:
            was = told[key]
            diff = []
            if was["planned"] and not c["planned"]:
                diff.append("it is now listed as a power cut")
            elif c["planned"] and _moved(was["start"], c["start"], tz):
                diff.append(f"starts {_say(c['start'], tz) or 'at a time not given'}, was {_say(was['start'], tz) or 'not given'}")
            if _moved(was["fix"], c["fix"], tz):
                diff.append(f"power back by {_say(c['fix'], tz) or 'a time not given'}, was {_say(was['fix'], tz) or 'not given'}")
            if diff:
                told[key] = c
                news.say.append((key, f"Changed: {'; '.join(diff)}. {text}", True))
                news.log.append(f"Power cut for the postcode changed: {'; '.join(diff)}")
            else:
                news.standing.append((key, text))    # (the times kept are those told: small changes add up to one worth telling)
        seen.add(key)
    for key in [k for k in told if k not in seen]:
        was = told.pop(key)
        at = span(was, tz) if was["planned"] else None
        if at is not None and at[1] <= now:
            news.say.append((key, "", False))        # it has had its time: nothing to say
        elif was["planned"] and (at is None or at[0] > now):
            news.say.append((key, f"the planned power cut{f' of {start}' if (start := _say(was['start'], tz)) else ''} is no longer listed for your postcode: "
                                  f"cancelled or moved. (Listed by {who}.)", False))
            news.log.append("The planned power cut for the postcode is no longer listed")
        else:
            news.say.append((key, f"the power cut for your postcode is no longer listed by {who}: the power should be back.", False))
            news.log.append("The power cut for the postcode is no longer listed")
    return news


def stored(raw: Any) -> dict[str, Told]:
    """What the user was told of, as kept over a restart; anything damaged is left out."""
    return {k: {f: c[f] for f in FIELDS} for k, c in (raw.items() if isinstance(raw, dict) else [])
            if isinstance(k, str) and k.startswith(KEY) and isinstance(c, dict) and set(FIELDS) <= set(c)
            and isinstance(c["ref"], str) and isinstance(c["planned"], bool) and all(c[f] is None or isinstance(c[f], str) for f in ("start", "fix"))}


# ---------------------------------------------------------------- what the network operator may owe (#1444)

NORMAL_H = 12                # Ofgem's guaranteed standards: in normal weather, where fewer than 5,000 homes were off; else 24, or 48 in the worst storms
SHORT_H, MANY = 3, 4         # more than this many power cuts of at least this long in a year to 31 March: a payment that has to be asked for
RULES = "www.ofgem.gov.uk/power-cuts"


def _year_from(t: datetime) -> datetime:
    """1 April before (or on) it."""
    return t.replace(year=t.year - (t.month < 4), month=4, day=1, hour=0, minute=0, second=0, microsecond=0)


def _long(a: datetime, b: datetime) -> str:
    mins = int((b.astimezone(timezone.utc) - a.astimezone(timezone.utc)).total_seconds() // 60)
    return f"{mins // 60} h {mins % 60} min"


def claim(spans: list[tuple[datetime, datetime]], now: datetime, told: str) -> tuple[str, str] | None:
    """(what it is for, the message) where a power cut that has ended may be worth a payment and `told`, the last it was said of,
    is not it. `spans`: the power cuts that are over, in order. Said within a week of its end."""
    if not spans:
        return None
    last = tuple(t.timestamp() for t in spans[-1])        # (real time: two times of one zone are taken from each other by the clock on the wall, #1449)
    a, b = (t.astimezone(now.tzinfo) for t in spans[-1])
    mark = a.isoformat(timespec="minutes")
    hours = (last[1] - last[0]) / 3600
    if mark == told or not 0 <= now.timestamp() - last[1] < 7 * 86400:
        return None
    first = _year_from(a)
    many = [x for x in spans if x[0] >= first and x[1].timestamp() - x[0].timestamp() >= SHORT_H * 3600]
    when = f"The power was off for {_long(a.astimezone(timezone.utc), b.astimezone(timezone.utc))}, from {a:%H:%M on %d-%m-%Y} to {b:%H:%M on %d-%m-%Y}, as your battery saw it."
    out = []
    if hours >= NORMAL_H:
        out.append(f"Your network operator normally owes a payment after {NORMAL_H} hours without power (24 where 5,000 or more homes were off or in a severe "
                   "storm, 48 in the very worst). It should come by itself: if nothing has after a few months, ask them for it with these times.")
    if len(many) > MANY and hours >= SHORT_H:
        out.append(f"It is power cut number {len(many)} of {SHORT_H} hours or more since 1 April: more than {MANY} in a year to 31 March can be worth a "
                   "payment that you have to ask your network operator for.")
    return (mark, f"{when} {' '.join(out)} The rules (England, Scotland and Wales): {RULES}") if out else None
