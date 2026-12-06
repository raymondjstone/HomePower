"""Sockets in the control loop: reading their sensors each cycle, adding up their energy and cost, and what the panel and the
Flow chart show of them (core/sockets.py). A socket is only ever read. A smart meter's circuit channel is a socket too
(core/meters.circuit_sockets), read from that meter's reading this cycle rather than from a sensor of its own.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from datetime import datetime

from .core.meter import MeterReader
from .core.meters import MeterReading, all_sockets
from .core.sockets import NOISE_W, STALE_S, SocketLog, branches, socket_watts
from .coord_base import _LOGGER

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .core.energy import EnergyMeter
    from .core.insights import UsageHistory
    from .manager import HomePowerManager


def socket_energy_key(sid: str) -> str:
    """HomePower's own lifetime total for a socket (core/energy.EnergyMeter key; "<key>_in" is the energy it drew)."""
    return f"sock:{sid}"


class CoordSocketsMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        manager: HomePowerManager
        meter: EnergyMeter
        usage: UsageHistory

    sockets: list[dict[str, Any]]                  # the sockets added by hand, then the meters' circuits (see _use_sockets)
    _hand_sockets: list[dict[str, Any]]
    _circuits: list[dict[str, Any]]
    meter_readings: dict[str, MeterReading]
    socket_readings: dict[str, dict[str, Any]]
    socket_log: SocketLog
    _socket_reader: MeterReader

    def _init_sockets(self, data: dict[str, Any] | None) -> None:
        self.sockets = []
        self._hand_sockets, self._circuits = [], []
        self.socket_readings = {}
        self.socket_log = SocketLog(data)
        self._socket_reader = MeterReader()

    def set_sockets(self, sockets: list[dict[str, Any]]) -> None:
        """The sockets added by hand to read (stored settings, checked): a removed one's reading goes."""
        self._hand_sockets = list(sockets)
        self._use_sockets()

    def set_circuits(self, circuits: list[dict[str, Any]]) -> None:
        """The smart meters' circuit channels (core/meters.circuit_sockets), read as sockets. One that is no longer a circuit
        (its meter removed, or its channel now measures something else) is forgotten: its energy, its days and its reading."""
        self._circuits = list(circuits)
        self._use_sockets()

    def _use_sockets(self) -> None:
        was = list(getattr(self, "sockets", []))
        before = {s["socket_id"]: (s["entity"], bool(s.get("invert"))) for s in was}
        self.sockets = all_sockets(getattr(self, "_hand_sockets", []), getattr(self, "_circuits", []))
        keep = {s["socket_id"] for s in self.sockets}
        for s in was:
            if s.get("meter") and s["socket_id"] not in keep:
                key = socket_energy_key(s["socket_id"])
                for end in ("_in", "_out"):
                    self.meter.totals.pop(key + end, None)
                self.meter.add(key, 0.0, None)
                self.socket_log.forget(s["socket_id"])
        for s in self.sockets:     # another sensor (or Reverse changed): its counter and power start again, never across the change
            if before.get(s["socket_id"], (s["entity"], bool(s.get("invert")))) != (s["entity"], bool(s.get("invert"))):
                self._socket_reader._c.pop(f"sock:{s['socket_id']}", None)
                self.meter.add(socket_energy_key(s["socket_id"]), 0.0, None)
        self.socket_readings = {k: v for k, v in self.socket_readings.items() if k in keep}

    def _read_sockets(self) -> None:
        """Each socket's power now, from its sensor's state: a power sensor as it is, an energy counter worked out into power.
        A reading of power drawn with no update for STALE_S is shown, but not counted as what it draws now (0 W
        may stay unreported for hours: it stands)."""
        from homeassistant.util import dt as dt_util
        import time as _time

        now_m, now_u = _time.monotonic(), dt_util.utcnow()
        out: dict[str, dict[str, Any]] = {}
        for s in list(getattr(self, "sockets", [])):
            sid = s["socket_id"]
            try:
                if s.get("meter"):
                    out[sid] = self._read_circuit(s)
                    continue
                st = self.hass.states.get(s["entity"])
                if st is None:
                    out[sid] = {"w": None, "online": False, "stale": False, "age_s": None, "error": "the sensor is not in Home Assistant"}
                    continue
                raw = self._socket_reader.read(f"sock:{sid}", st.state, st.attributes.get("unit_of_measurement"), now_m)
                seen = getattr(st, "last_reported", None) or st.last_updated
                age = max(0.0, (now_u - seen).total_seconds())
                counter = str(st.attributes.get("unit_of_measurement") or "").strip().lower() in ("wh", "kwh", "mwh")
                # a counter only ever goes up, so what is worked out from it is never the wrong way round: Reverse is for power
                w, err = socket_watts(raw, bool(s.get("invert")) and not counter)
                if raw is None and err is None:
                    err = ("the sensor has no reading (unavailable)" if st.state in ("unavailable", "unknown", "")
                           else "waiting for its energy counter to move" if counter
                           else f"the sensor reads '{str(st.state)[:40]}', not a number")
                out[sid] = {"w": None if w is None else round(w, 1), "online": w is not None, "stale": w is not None and w > NOISE_W and age > STALE_S,
                            "age_s": round(age), "error": err}
            except Exception:  # noqa: BLE001 - one socket that cannot be read must never stop the cycle
                _LOGGER.debug("could not read socket %s", sid, exc_info=True)
                out[sid] = {"w": None, "online": False, "stale": False, "age_s": None, "error": "could not be read"}
        self.socket_readings = out

    def _read_circuit(self, s: dict[str, Any]) -> dict[str, Any]:
        """A meter's circuit channel as a socket's reading, from the meter's reading this cycle."""
        r = getattr(self, "meter_readings", {}).get(s["meter"])
        if r is None or not r.online:
            return {"w": None, "online": False, "stale": False, "age_s": None,
                    "error": f"its meter has no reading: {r.error}" if r is not None and r.error else "its meter has no reading"}
        raw = r.channels.get(s["channel"])
        w, err = socket_watts(raw, bool(s.get("invert")))
        age = float((r.info.get("channel_age_s") or {}).get(s["channel"], r.info.get("age_s")) or 0.0)
        if raw is None and err is None:
            err = "this part of the meter has no reading"
        elif err and w is None and raw is not None:       # (its Reverse is the meter's: Edit its meter)
            err = err.replace("tick Reverse", "tick Reverse on this part of the meter (Edit its meter)").replace("a socket can draw", "a circuit can draw")
        return {"w": None if w is None else round(w, 1), "online": w is not None, "stale": w is not None and w > NOISE_W and age > STALE_S,
                "age_s": round(age), "error": err}

    def _account_sockets(self, now: datetime, wall: float, price: float | None) -> None:
        """Each socket's energy: its lifetime total (its Home Assistant energy sensor) and its half hours of today, with what
        that energy cost at the price of the moment. An old reading adds nothing (the gap is not filled in with it)."""
        day, slot = now.strftime("%Y-%m-%d"), now.hour * 2 + now.minute // 30
        for s in list(getattr(self, "sockets", [])):
            sid = s["socket_id"]
            r = self.socket_readings.get(sid) or {}
            w = r.get("w") if not r.get("stale") else None
            kwh, _ = self.meter.add(socket_energy_key(sid), wall, w)
            self.socket_log.add(day, slot, sid, kwh, price)

    def _backup_port_w(self, actuals: dict[str, Any]) -> float:
        """What the sockets on the batteries' backup ports draw now (each battery read this cycle): a battery's power includes
        it, so it is taken off the house's figure worked out from the flows. An old reading, or one feeding a battery, adds
        nothing; nor does one on a battery whose AC figure is its grid side only, without its backup port (#318)."""
        total = 0.0
        for s in list(getattr(self, "sockets", [])):
            a = actuals.get(s.get("parent") or "")
            r = self.socket_readings.get(s["socket_id"]) or {}
            if (a is not None and a.online and not s.get("feeds_battery") and r.get("w") is not None and not r.get("stale")
                    and not (a.ac_w is not None and a.ac_port_apart)):
                total += float(r["w"])
        return total

    def _house_today_kwh(self, day: str) -> float | None:
        d = self.usage.days.get(day) or {}
        return sum(d["load"]) if "load" in d else None

    def socket_flow(self, house_w: float | None) -> dict[str, Any] | None:
        """The Flow chart's branches out of the house (None with no sockets)."""
        if not getattr(self, "sockets", None):
            return None
        try:
            return branches(self.sockets, self.socket_readings, house_w)
        except Exception:  # noqa: BLE001 - part of the live view, which must always be sent
            _LOGGER.debug("socket flow failed", exc_info=True)
            return None

    def sockets_view(self, now: datetime) -> dict[str, Any]:
        """Each socket for the Sockets tab: its reading now and its energy, share and cost today and over the last week."""
        day = now.strftime("%Y-%m-%d")
        house = self._house_today_kwh(day)
        out: dict[str, Any] = {}
        for s in list(getattr(self, "sockets", [])):
            sid = s["socket_id"]
            try:
                out[sid] = {**(self.socket_readings.get(sid) or {"w": None, "online": False, "pending": True}),
                            **self.socket_log.view(sid, day, None if s.get("feeds_battery") or s.get("parent") else house),   # not the house's
                            "lifetime_kwh": round(self.meter.get(socket_energy_key(sid) + "_in"), 3)}
            except Exception:  # noqa: BLE001 - part of the live view
                _LOGGER.debug("socket view failed", exc_info=True)
                out[sid] = {"w": None, "online": False}
        return out
