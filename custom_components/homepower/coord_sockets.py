"""Sockets in the control loop: reading their sensors each cycle, adding up their energy and cost, and what the panel and the
Flow chart show of them (core/sockets.py). A socket is only ever read. A smart meter's circuit channel is a socket too
(core/meters.circuit_sockets), read from that meter's reading this cycle rather than from a sensor of its own.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from datetime import datetime

from .core.meter import _ENERGY_KWH, MeterReader, unit_key
from .core.meters import MeterReading, all_sockets
from .core.models import backup_port_w
from .core.sockets import NOISE_W, SOCKET_MAX_W, STALE_S, SocketLog, SteadyGaps, branches, port_estimates, socket_watts
from .coord_base import _LOGGER

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .core.advice import HouseNights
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
        shown_actuals: Any
        nights: HouseNights

    sockets: list[dict[str, Any]]                  # the sockets added by hand, then the meters' circuits (see _use_sockets)
    _hand_sockets: list[dict[str, Any]]
    _circuits: list[dict[str, Any]]
    meter_readings: dict[str, MeterReading]
    socket_readings: dict[str, dict[str, Any]]
    socket_log: SocketLog
    _socket_reader: MeterReader
    _socket_gaps: SteadyGaps
    _socket_last: dict[str, tuple[float, float]]   # each socket's last good reading (W) and when (monotonic)

    def _init_sockets(self, data: dict[str, Any] | None, gaps: Any = None) -> None:
        self.sockets = []
        self._hand_sockets, self._circuits = [], []
        self.socket_readings = {}
        self._socket_last = {}
        self.socket_log = SocketLog(data)
        self._socket_gaps = SteadyGaps(gaps)
        self._socket_reader = MeterReader(SOCKET_MAX_W)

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
        for sid in {s["socket_id"] for s in was} - keep:
            self._socket_gaps.forget(sid)
            self.nights.forget(sid)
        for s in was:
            if s.get("meter") and s["socket_id"] not in keep:
                self.meter.forget(socket_energy_key(s["socket_id"]))
                self.socket_log.forget(s["socket_id"])
        for s in self.sockets:     # another sensor (or Reverse changed): its counter and power start again, never across the change
            if before.get(s["socket_id"], (s["entity"], bool(s.get("invert")))) != (s["entity"], bool(s.get("invert"))):
                self._socket_reader._c.pop(f"sock:{s['socket_id']}", None)
                self._socket_last.pop(s["socket_id"], None)
                self._socket_gaps.forget(s["socket_id"])
                self.meter.add(socket_energy_key(s["socket_id"]), 0.0, None)
        self.socket_readings = {k: v for k, v in self.socket_readings.items() if k in keep}
        self._socket_last = {k: v for k, v in self._socket_last.items() if k in keep}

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
                counter = unit_key(st.attributes.get("unit_of_measurement")) in _ENERGY_KWH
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
        self._socket_last.update({sid: (r["w"], now_m) for sid, r in out.items() if r["w"] is not None and not r["stale"]})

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
        that energy cost at the price of the moment. An old reading adds nothing until the next one shows the sensor was alive
        all along (core/sockets.SteadyGaps)."""
        day, slot = now.strftime("%Y-%m-%d"), now.hour * 2 + now.minute // 30
        for s in list(getattr(self, "sockets", [])):
            sid = s["socket_id"]
            r = self.socket_readings.get(sid) or {}
            w = r.get("w") if not r.get("stale") else None
            up = (self._socket_reader.take_kwh(f"sock:{sid}") if not s.get("meter")
                  else getattr(self, "_counts", {}).get(s["meter"], ({}, {}))[1].get(s["channel"]))
            if up is not None:                 # an energy counter: what it counted, not its power added up again (#847)
                self.meter.count(socket_energy_key(sid), up)
                kwh = up
            else:
                if r.get("stale"):
                    self._socket_gaps.hold(sid, float(r["w"]), wall, day, slot, price, self.meter.counted_to(socket_energy_key(sid)))
                else:
                    for g_day, g_slot, g_kwh, g_price in self._socket_gaps.settle(sid, w, wall):
                        self.meter.count(socket_energy_key(sid), g_kwh)
                        self.socket_log.add(g_day, g_slot, sid, g_kwh, g_price)
                kwh, _ = self.meter.add(socket_energy_key(sid), wall, w, bridge=True)       # (gone for a moment only: #1022)
            self.socket_log.add(day, slot, sid, kwh, price)

    def _port_estimates(self, actuals: dict[str, Any]) -> dict[str, float]:
        """What the sockets on the batteries' backup ports with no reading now must be drawing (core/sockets.port_estimates),
        from what each battery says its port gives; a last reading stands for STALE_S."""
        import time as _time

        now_m = _time.monotonic()
        return port_estimates(self.sockets, self.socket_readings, {did: backup_port_w(a) for did, a in actuals.items() if a.online},
                              {sid: w for sid, (w, at) in self._socket_last.items() if now_m - at <= STALE_S},
                              {s["socket_id"]: w for s in self.sockets if s.get("parent") and (w := self.socket_log.usual_w(s["socket_id"])) is not None})

    def _backup_port_w(self, actuals: dict[str, Any]) -> float:
        """What the sockets on the batteries' backup ports draw now (each battery read this cycle): a battery's power includes
        it, so it is taken off the house's figure worked out from the flows. One with no reading now counts as what the port
        must be giving it (#556). One feeding a battery adds nothing; nor does one on a battery whose AC figure is its grid side only, without its backup port (#318)."""
        total = 0.0
        est = self._port_estimates(actuals)
        for s in list(getattr(self, "sockets", [])):
            a = actuals.get(s.get("parent") or "")
            r = self.socket_readings.get(s["socket_id"]) or {}
            w = est.get(s["socket_id"]) if r.get("w") is None or r.get("stale") else r["w"]
            if a is not None and a.online and not s.get("feeds_battery") and w is not None and not (a.ac_w is not None and a.ac_port_apart):
                total += float(w)
        return total

    def _ports_total_w(self, actuals: dict[str, Any]) -> float:
        """What every backup port gives its sockets now and the house's figure leaves out (#784): what _backup_port_w takes off,
        and the ports of batteries whose AC figure is its grid side only (by their sockets or their own reading, the larger)."""
        total, est = self._backup_port_w(actuals), self._port_estimates(actuals)
        for did, a in actuals.items():
            if not (a.online and a.ac_w is not None and a.ac_port_apart):
                continue
            socks = 0.0
            for s in self.sockets:
                if s.get("parent") == did and not s.get("feeds_battery"):
                    r = self.socket_readings.get(s["socket_id"]) or {}
                    w = est.get(s["socket_id"]) if r.get("w") is None or r.get("stale") else r["w"]
                    socks += float(w or 0.0)
            total += max(socks, backup_port_w(a) or 0.0)
        return total

    def _house_today_kwh(self, day: str) -> float | None:
        d = self.usage.days.get(day) or {}
        return sum(d["load"]) if "load" in d else None

    def socket_flow(self, house_w: float | None) -> dict[str, Any] | None:
        """The Flow chart's branches out of the house (None with no sockets)."""
        if not getattr(self, "sockets", None):
            return None
        try:
            return branches(self.sockets, self.socket_readings, house_w, self._port_estimates(self.shown_actuals()))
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
