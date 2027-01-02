"""What was last known just before Home Assistant stopped, for entities that are often not back yet when HomePower starts: loads
that were busy, grid events that ran, a storm number, planned power cuts, the night's low (#852), dispatches (#853)."""
from __future__ import annotations

from datetime import datetime, timedelta
from math import isfinite
from typing import Any

FROM_START_S = 3600          # stopped for longer than this: a load or event that ran then is not taken as still running

Cut = tuple[datetime, datetime, str]
Dispatches = tuple[str, list[tuple[datetime, datetime]]]          # (its entity, the windows it listed)
NIGHT = ("night", "low", "low_for")


def dump(now: datetime, mono: float, loads: dict[tuple[str, Any], float], events: dict[str, float], storm_until: float,
         weather: dict[str, Any], dispatches: Dispatches) -> dict[str, Any]:
    """`loads`, `events`: when each was last seen busy / running (monotonic, as `mono` now)."""
    cuts = weather.get("outages") or []
    return {"at": now.isoformat(), "loads": [[e, w, round(mono - t)] for (e, w), t in loads.items()],
            "events": {e: round(mono - t) for e, t in events.items()}, "storm_s": max(0, round(storm_until - mono)),
            "cuts": [[a.isoformat(), b.isoformat(), n] for a, b, n in cuts], "cuts_for": weather.get("outages_for") if cuts else None,
            "night": {k: weather.get(k) for k in NIGHT} if weather.get("low") is not None else None,
            "dispatch": [dispatches[0], [[a.isoformat(), b.isoformat()] for a, b in dispatches[1]]]}


def load(d: Any, now: datetime, mono: float) -> tuple[dict[tuple[str, Any], float], dict[str, float], float, dict[str, Any], Dispatches]:
    """(busy loads, running events, storm until, planned cuts and the night's low, dispatches) as they were saved. Time stopped does not count for the loads and
    events: their sensors could not be read then."""
    loads: dict[tuple[str, Any], float] = {}
    events: dict[str, float] = {}
    try:
        gone = (now - datetime.fromisoformat(d["at"])).total_seconds()
        if 0 <= gone <= FROM_START_S:
            loads = {(str(e), None if w is None else float(w)): mono - max(0.0, float(t)) for e, w, t in d["loads"]}
            events = {str(e): mono - max(0.0, float(t)) for e, t in d["events"].items()}
        storm = mono + min(float(d["storm_s"]), FROM_START_S) - max(0.0, gone)
        if not isfinite(storm):
            raise ValueError("no time")
        cuts: list[Cut] = [(datetime.fromisoformat(a), datetime.fromisoformat(b), str(n)) for a, b, n in d["cuts"]]
        # (as calendar_spans gives them: both with a time zone, or both dates)
        cuts = [c for c in cuts if (c[0].tzinfo is None) == (c[1].tzinfo is None) and c[1] - c[0] > timedelta()]
        weather: dict[str, Any] = {"outages": cuts, "outages_for": str(d["cuts_for"])} if cuts else {}
        if d["night"]:
            weather.update(night=str(d["night"]["night"]), low=float(d["night"]["low"]), low_for=str(d["night"]["low_for"]))
        ent, windows = d["dispatch"]
        slots = [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in windows]
        return loads, events, storm, weather, (str(ent), [w for w in slots if w[0].tzinfo is not None and w[1].tzinfo is not None])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):         # none saved, or a damaged save
        return {}, {}, -1e18, {}, ("", [])
