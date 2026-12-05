"""The IHD tab's Octopus Home Mini (core/octopus.py, drivers/octopus_api.py): the account's electricity meters read
through Octopus's API once a minute (slower after a failure), kept for the sensors (sensor_octopus.py), the panel and
the grid reading."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import logging
import time
from collections.abc import Callable
from datetime import timedelta

from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .core import octopus as octo
from .drivers.octopus_api import OctopusClient

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


class OctoMeterState:
    """One electricity meter: what the account says it is, and its last reading."""

    def __init__(self, conf: dict[str, Any], n: int = 1) -> None:
        self.device_id, self.mpan, self.serial = str(conf["device_id"]), str(conf.get("mpan") or ""), str(conf.get("serial") or "")
        self.n = n                                 # (named by its place, not its serial: the name shows in diagnostics)
        self.reading: octo.OctoReading | None = None
        self.at: float | None = None              # monotonic time the reading was got

    @property
    def name(self) -> str:
        return "Octopus Home Mini" if self.n == 1 else f"Octopus Home Mini {self.n}"

    def live(self, now: float | None = None) -> bool:
        """Its power is the power now: got lately, and the Home Mini still sending."""
        r = self.reading
        if r is None or self.at is None or r.power_w is None or r.read_at is None:
            return False
        if (time.monotonic() if now is None else now) - self.at >= octo.LIVE_S:
            return False
        return (dt_util.utcnow() - r.read_at).total_seconds() < octo.STALE_S

    def view(self) -> dict[str, Any]:
        r = self.reading
        return {"device_id": self.device_id, "name": self.name, "serial": self.serial, "live": self.live(),
                "reading": None if r is None else {"power_w": r.power_w, "today_kwh": r.today_kwh, "import_kwh": r.import_kwh,
                                                   "export_kwh": r.export_kwh, "read_at": r.read_at.isoformat() if r.read_at else None}}


class OctopusAccount:
    def __init__(self, hass: HomeAssistant, conf: dict[str, Any], session: Any = None) -> None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        self.hass, self.conf = hass, conf
        self.client = OctopusClient(session or async_get_clientsession(hass), str(conf["key"]))
        self.meters = [OctoMeterState(m, n + 1) for n, m in enumerate(
            [m for m in conf.get("meters") or [] if isinstance(m, dict) and m.get("device_id")])]
        self.changed: Callable[[], None] | None = None
        self.error = ""
        self.auth_failed = False
        self._unsub: Callable[[], None] | None = None
        self._busy = False
        self._stopped = False
        self._next = 0.0                          # monotonic time of the next read
        self._wait = float(octo.POLL_S)

    def start(self) -> None:
        from homeassistant.helpers.event import async_track_time_interval

        self._unsub = async_track_time_interval(self.hass, self._tick, timedelta(seconds=octo.POLL_S))
        self._tick()

    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _tick(self, _now: Any = None) -> None:          # (a callback: on the event loop, where its read can be started)
        if self._busy or self._stopped or self.auth_failed or not self.meters or time.monotonic() < self._next:
            return
        self._busy = True
        self.hass.async_create_background_task(self.poll(), "homepower octopus")

    async def poll(self) -> None:
        try:
            start = dt_util.start_of_local_day()
            end = start + timedelta(days=1)
            for m in self.meters:
                got = octo.telemetry(await self.client.telemetry(m.device_id, start, end))
                if got is not None:
                    m.reading, m.at = got, time.monotonic()
                elif m.reading is not None and m.reading.read_at is not None and dt_util.as_local(m.reading.read_at) < start:
                    m.reading = None                     # (a new day with no half hour yet: yesterday's is not today's)
            self.error, self._wait = "", float(octo.POLL_S)
            self._next = time.monotonic() + octo.POLL_S * len(self.meters) - 1   # (one request a minute in all, #237)
        except octo.OctoAuthError as err:
            self.auth_failed, self.error = True, str(err)     # not asked again with a refused key until it is saved again
            _LOGGER.warning("Octopus Home Mini: %s", err)
        except octo.OctoError as err:
            if self.error != str(err):
                _LOGGER.info("Octopus Home Mini: %s", err)
            self.error = str(err)
            self._wait = min(self._wait * 2, octo.BACKOFF_MAX_S)          # a rate limit or an outage: ask less often
            self._next = time.monotonic() + self._wait
        finally:
            self._busy = False
        if self.changed is not None and not self._stopped:
            self.changed()

    def power_w(self) -> tuple[float, float, str] | None:
        """The first meter's power now (+ importing), its age (s) and name, while live."""
        now = time.monotonic()
        for m in self.meters:
            if m.live(now) and m.reading is not None and m.reading.power_w is not None and m.at is not None:
                return m.reading.power_w, round(now - m.at, 1), m.name
        return None

    def meter(self, device_id: str) -> OctoMeterState | None:
        return next((m for m in self.meters if m.device_id == device_id), None)

    def view(self) -> dict[str, Any]:
        return {"account": self.conf.get("account", ""), "error": self.error, "auth_failed": self.auth_failed,
                "gas_meters": int(self.conf.get("gas_meters") or 0), "meters": [m.view() for m in self.meters]}
