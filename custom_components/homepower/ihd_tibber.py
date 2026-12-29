"""The IHD tab's Tibber Pulse (core/tibber.py, drivers/tibber_api.py): its bridge read every few seconds on the home
network, the reading kept for the sensors (sensor_tibber.py), the panel and the grid reading."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import logging
import time
from collections.abc import Callable
from datetime import timedelta

from homeassistant.core import callback

from .core import tibber as tb
from .drivers.tibber_api import TibberAuthError, TibberBridgeClient

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
NAME = "Tibber Pulse"


class TibberPulse:
    def __init__(self, hass: HomeAssistant, conf: dict[str, Any], session: Any = None) -> None:
        if session is None:
            from homeassistant.helpers.aiohttp_client import async_get_clientsession

            session = async_get_clientsession(hass)
        self.hass, self.conf = hass, conf
        self.client = TibberBridgeClient(session, str(conf["host"]), str(conf["password"]),
                                         int(conf.get("node") or 1))
        self.reading: tb.TibberReading | None = None
        self.at: float | None = None
        self.error = ""
        self.auth_failed = False
        self.changed: Callable[[], None] | None = None
        self._unsub: Callable[[], None] | None = None
        self._busy = False
        self._stopped = False
        self._frame: bytes = b""
        self._frame_at = 0.0           # monotonic time the newest frame was first seen
        self._sums = False             # a frame has passed its checksum: from then on one that does not is left out

    @property
    def uid(self) -> str:
        return f"{self.conf['host']}_{int(self.conf.get('node') or 1)}".lower().replace(":", "-").replace(".", "-")

    def fresh(self, now: float | None = None) -> bool:
        return self.at is not None and (time.monotonic() if now is None else now) - self.at < tb.STALE_S

    def start(self) -> None:
        from homeassistant.helpers.event import async_track_time_interval

        self._unsub = async_track_time_interval(self.hass, self._tick, timedelta(seconds=tb.POLL_S))
        self._tick()

    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _tick(self, _now: Any = None) -> None:          # (a callback: on the event loop, where its read can be started)
        if self._busy or self._stopped or self.auth_failed:
            return
        self._busy = True
        self.hass.async_create_background_task(self.poll(), "homepower tibber")

    async def poll(self) -> None:
        try:
            data = await self.client.frame()
            got, now = tb.reading(tb.sml_values(data)), time.monotonic()
            if tb.sound(data):
                self._sums = True
            elif self._sums:
                raise tb.TibberError("the last frame came damaged (its checksum is wrong), so it is left out")
            if data != self._frame:
                self._frame, self._frame_at = data, now
            elif now - self._frame_at > tb.SAME_S:         # the bridge serves the last frame for ever (#979)
                raise tb.TibberError("the Pulse has stopped sending: the bridge has only an old reading (is its battery flat?)")
            self.reading, self.at, self.error = got, now, ""
        except TibberAuthError as err:
            self.auth_failed, self.error = True, str(err)     # not asked again with a refused password until saved again
            _LOGGER.warning("Tibber Pulse: %s", err)
        except tb.TibberError as err:
            if self.error != str(err):
                _LOGGER.info("Tibber Pulse: %s", err)
            self.error = str(err)
        finally:
            self._busy = False
        if self.changed is not None and not self._stopped:
            self.changed()

    def power_w(self) -> tuple[float, float, str] | None:
        now = time.monotonic()
        if self.fresh(now) and self.reading is not None and self.reading.power_w is not None and self.at is not None:
            return self.reading.power_w, round(now - self.at, 1), NAME
        return None

    def view(self) -> dict[str, Any]:
        return {"host": self.conf.get("host", ""), "node": int(self.conf.get("node") or 1), "online": self.fresh(),
                "error": self.error, "auth_failed": self.auth_failed,
                "reading": self.reading.view() if self.reading is not None else None}
