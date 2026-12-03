"""Notice when a battery's firmware changes (HA-free).

A firmware update can move registers, change what a command does or add local control (an EcoFlow ES5000 gained Modbus
in 1.1.7.28). Each battery's reported version is remembered; a new one is recorded with the date, so HomePower can say so
and point at the checks worth running again."""
from __future__ import annotations

from typing import Any

KEEP = 10


class FirmwareLog:
    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.seen: dict[str, str] = {}                          # battery -> the version last seen
        self.history: dict[str, list[list[str]]] = {}           # battery -> [[date, old, new], ...], oldest first
        src = data if isinstance(data, dict) else {}
        for k, v in (src.get("seen") or {}).items() if isinstance(src.get("seen"), dict) else ():
            if isinstance(v, str) and v:
                self.seen[k] = v
        for k, v in (src.get("history") or {}).items() if isinstance(src.get("history"), dict) else ():
            if isinstance(v, list):
                self.history[k] = [[str(x) for x in r] for r in v if isinstance(r, list) and len(r) == 3][-KEEP:]

    def observe(self, did: str, version: str | None, day: str) -> tuple[str, str] | None:
        """The battery reports `version`: returns (old, new) when it changed since last seen, else None (the first sighting
        is only remembered)."""
        v = (version or "").strip()
        if not v:
            return None
        old = self.seen.get(did)
        self.seen[did] = v
        if old is None or old == v:
            return None
        self.history.setdefault(did, []).append([day, old, v])
        self.history[did] = self.history[did][-KEEP:]
        return old, v

    def forget(self, did: str) -> None:
        self.seen.pop(did, None)
        self.history.pop(did, None)

    def dump(self) -> dict[str, Any]:
        return {"seen": self.seen, "history": self.history}


def advice(driver: str) -> str:
    """What is worth checking after an update, by how HomePower talks to the battery."""
    if driver == "anker_modbus":
        return "Run Test control again, and compare its registers (Diagnostics > Registers) in case the update moved any."
    if driver == "ecoflow_stream":
        return ("Run Test control again. Newer EcoFlow firmware can add local control: Diagnostics > Find local control ports "
                "shows whether it opened one.")
    return "Run Test control again before relying on control."
