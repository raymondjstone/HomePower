"""One battery's story: what it was told and why, and what happened, newest first (HA-free).

Two records already exist: the decisions (each change of instruction, with the reason and the readings behind it) and
the events log (commands sent, results, alerts, hand-backs). This puts one battery's entries from both in one list."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

SHOWN = ("charge_pct", "grid_w", "price_now", "cheap_rate", "backup_mode", "away", "forecast_kwh", "reserve_floor_pct", "solar_ceiling_pct")


UNSENT = {"monitor_only": "monitor only", "test_run": "test run", "protected": "the battery's own protection is active",
          "waiting": "waiting for you to allow the first command", "offline": "the battery is offline",
          "limit": "today's limit of commands reached"}


def timeline(did: str, decisions: Iterable[dict[str, Any]], events: Iterable[tuple[str, str, str] | list[str]], limit: int = 60) -> list[dict[str, Any]]:
    """[{"t", "kind": "decision" | "event", "text", "inputs"}] for one battery, newest first."""
    out: list[dict[str, Any]] = []
    for d in decisions:
        if d.get("did") != did:
            continue
        mode, pw = d.get("mode") or "auto", d.get("power_w")
        inputs = {k: v for k, v in (d.get("inputs") or {}).items() if k in SHOWN and v not in (None, False)}
        unsent = f" (planned, not sent: {UNSENT.get(str(d['unsent']), 'paused')})" if d.get("unsent") else ""        # (#1246)
        out.append({"t": d.get("t", ""), "kind": "decision", "text": f"{mode}{f' {pw} W' if pw else ''}: {d.get('reason', '')}{unsent}",
                    "inputs": inputs})
    for e in events:
        if len(e) >= 3 and e[1] == did:
            out.append({"t": str(e[0]), "kind": "event", "text": str(e[2]), "inputs": {}})
    def when(x: dict[str, Any]) -> float:
        try:      # as real instants: around a clock change the text of two times does not sort the way they happened
            return datetime.fromisoformat(x["t"]).timestamp()
        except (TypeError, ValueError):
            return 0.0
    out.sort(key=when, reverse=True)
    return out[:limit]
