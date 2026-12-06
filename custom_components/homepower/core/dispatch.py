"""Intelligent Octopus extra cheap slots ("dispatches"), HA-free.

The Octopus Energy integration's intelligent dispatching binary sensor is on while a dispatch runs and lists the coming ones in
its `planned_dispatches` attribute ([{start, end, charge_in_kwh, source, location}, ...]). Octopus charges the whole house at
the cheap rate during a dispatch, even outside the fixed cheap window, so those times are priced at the cheap rate here: goals
and the day plan can use them, and everything that asks "is it cheap now?" sees them as cheap."""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

from .rates import _END, _START, Slot, _dt, _first

FOUND = re.compile(r"^binary_sensor\.octopus_energy_.+_intelligent_dispatching$")
MAX_LEN = timedelta(hours=12)        # a dispatch longer than this is damaged data, not a real slot
# only Octopus's own smart charging is billed at the cheap rate; a bump charge (asked for by hand) is at the normal rate. No
# source counts as smart, as the Octopus Energy integration takes it (get_applicable_dispatch_periods) (#336)
SMART_SOURCES = ("smart-charge", "smart")


def find_entity(entity_ids: Iterable[str]) -> str:
    """The Octopus Energy integration's dispatching sensor among `entity_ids`, or "" (the first, when there are several)."""
    return next((e for e in sorted(entity_ids) if FOUND.match(e)), "")


def dispatch_windows(attrs: dict[str, Any] | None, tz: tzinfo | None = None) -> list[tuple[datetime, datetime]]:
    """The planned dispatches as (start, end) UTC instants, sorted, overlapping ones merged. Damaged entries are skipped."""
    items = (attrs or {}).get("planned_dispatches")
    out: list[tuple[datetime, datetime]] = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        src = it.get("source")
        if src is not None and str(src).strip().lower() not in SMART_SOURCES:
            continue                     # a bump charge: not cheap
        s, e = _dt(_first(it, _START), tz), _dt(_first(it, _END), tz)
        if s is None or e is None or not timedelta(0) < e - s <= MAX_LEN:
            continue
        out.append((s.astimezone(timezone.utc), e.astimezone(timezone.utc)))
    merged: list[tuple[datetime, datetime]] = []
    for s, e in sorted(out):
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def running(windows: list[tuple[datetime, datetime]], now: datetime) -> bool:
    return any(s <= now < e for s, e in windows)


def overlay(slots: list[Slot], windows: list[tuple[datetime, datetime]], price: float) -> list[Slot]:
    """`slots` with each dispatch window cut out of them and added back at `price` (the cheap rate)."""
    if not windows:
        return list(slots)
    out: list[Slot] = []
    for sl in slots:
        pieces = [(sl.start, sl.end)]
        for ws, we in windows:
            nxt = []
            for a, b in pieces:
                if we <= a or ws >= b:
                    nxt.append((a, b))
                    continue
                if a < ws:
                    nxt.append((a, ws))
                if we < b:
                    nxt.append((we, b))
            pieces = nxt
        out += [Slot(a, b, sl.price) for a, b in pieces]
    out += [Slot(s, e, price) for s, e in windows]
    return sorted(out, key=lambda x: x.start)
