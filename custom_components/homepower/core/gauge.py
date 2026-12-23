"""A battery's charge reading that jumps or sticks (#416): its gauge needs recalibrating. HA-free.

A battery works its charge level out by counting what goes in and out, corrected now and then at full or empty. Between
those corrections the count drifts; when it is corrected the level jumps (31 % to 22 % in a moment), or before that it
sits stuck while energy plainly flows. A full charge (the full-charge reminder, #360) usually recalibrates it; the readings
around a jump are worth marking as bad data (Settings), so health and losses are not judged on them."""
from __future__ import annotations

from typing import Any

from .energy import finite, is_day

JUMP_PCT = 8.0               # a change this large ...
JUMP_FLOW_SHARE = 0.25       # ... while less than this share of the energy it stands for flowed since the level last changed
                             # (a level that refreshes slowly catches up in one step, with the energy flowed meanwhile)
STUCK_FLOW = 0.20            # the level unchanged while this share of the capacity flowed in, or out, on balance
STUCK_MIN_W = 100.0          # (a trickle under this is standby noise, not flow)
STUCK_TOP = 98.0             # at the top a battery balances its cells for hours at a steady level: not stuck
MAX_STEP_S = 120.0
KEEP_DAYS = 30
MAX_EVENTS = 60


class GaugeWatch:
    def __init__(self, data: Any = None) -> None:
        d = data if isinstance(data, dict) else {}
        raw = d.get("events")
        ev: list[Any] = raw if isinstance(raw, list) else []
        # (a damaged or hand-edited save: an event without its battery, time or levels is dropped, #440)
        self.events: list[dict[str, Any]] = [{**e, "from": finite(e["from"]), "to": finite(e["to"]),
                                              **({"kwh": finite(e.get("kwh"))} if e["kind"] == "stuck" else {})} for e in ev
                                             if isinstance(e, dict) and is_day(e.get("day")) and e.get("kind") in ("jump", "stuck")
                                             and isinstance(e.get("did"), str) and isinstance(e.get("at"), str) and "from" in e and "to" in e]
        self._last: dict[str, tuple[float, float]] = {}        # device -> (level, wall time)
        self._flow: dict[str, tuple[float, float]] = {}        # device -> (level it has sat at, kWh in less kWh out since)
        self._stuck: set[str] = set()                           # stuck now (said once per spell)
        self._since: dict[str, float] = {}                      # device -> kWh moved since its level last changed

    def dump(self) -> dict[str, Any]:
        return {"events": self.events}

    def forget(self, did: str) -> None:
        self.events = [e for e in self.events if e.get("did") != did]
        self._last.pop(did, None)
        self._flow.pop(did, None)
        self._since.pop(did, None)
        self._stuck.discard(did)

    def _add(self, e: dict[str, Any]) -> dict[str, Any]:
        self.events.append(e)
        days = sorted({x["day"] for x in self.events})[-KEEP_DAYS:]
        self.events = [x for x in self.events if x["day"] in days][-MAX_EVENTS:]
        return e

    def observe(self, did: str, day: str, at: str, wall: float, soc: float | None, power_w: float | None,
                capacity_wh: float) -> dict[str, Any] | None:
        """One reading; the event found (a jump, or stuck), else None."""
        if soc is None or capacity_wh <= 0:
            self._last.pop(did, None)
            self._flow.pop(did, None)
            self._since.pop(did, None)
            return None
        soc = finite(soc)
        last = self._last.get(did)
        self._last[did] = (soc, wall)
        step = wall - last[1] if last is not None else None
        if last is None or step is None or not 0 < step <= MAX_STEP_S:
            self._flow[did] = (soc, 0.0)
            self._since[did] = 0.0
            return None
        moved = abs(finite(power_w)) * step / 3_600_000                     # kWh this step
        cap = capacity_wh / 1000
        since = self._since.get(did, 0.0) + moved
        self._since[did] = 0.0 if soc != last[0] else since
        change = abs(soc - last[0])
        if change >= JUMP_PCT and since < JUMP_FLOW_SHARE * change / 100 * cap:
            self._flow[did] = (soc, 0.0)
            self._stuck.discard(did)
            return self._add({"did": did, "day": day, "at": at, "kind": "jump", "from": round(last[0], 1), "to": round(soc, 1)})
        sat, flow = self._flow.get(did, (soc, 0.0))
        if abs(soc - sat) >= 1:
            self._flow[did] = (soc, 0.0)
            self._stuck.discard(did)
            return None
        # in less out: a battery hovering (charging and discharging by turns around one level) moves energy without its level
        # having anywhere to go (#735)
        flow += (moved if finite(power_w) > 0 else -moved) if abs(finite(power_w)) >= STUCK_MIN_W and soc < STUCK_TOP else 0.0
        self._flow[did] = (sat, flow)
        if abs(flow) >= STUCK_FLOW * cap and did not in self._stuck:
            self._stuck.add(did)
            return self._add({"did": did, "day": day, "at": at, "kind": "stuck", "from": round(sat, 1), "to": round(sat, 1),
                              "kwh": round(abs(flow), 2)})
        return None

    def view(self, did: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("did") == did][-10:]


def message(name: str, e: dict[str, Any]) -> str:
    if e["kind"] == "jump":
        what = f"{name}'s charge level jumped from {e['from']:g}% to {e['to']:g}% at {e['at']} with almost nothing flowing."
    else:
        what = f"{name}'s charge level sat at {e['from']:g}% while about {e.get('kwh', 0):g} kWh went in or out."
    return (what + " Its gauge has drifted and needs recalibrating: a full charge usually does it. The readings around it "
            "can be marked as bad data in Settings, so health and losses are not judged on them.")
