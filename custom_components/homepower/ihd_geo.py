"""The IHD tab's geo display (core/geo.py, drivers/geo_api.py): its system read through geo's cloud every two minutes
(slower after a failure), kept for the sensors (sensor_geo.py), the panel and the grid reading."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import logging
import time
from collections.abc import Callable
from datetime import timedelta

from homeassistant.core import callback

from .core import geo
from .drivers.geo_api import GeoClient

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
NAME = "geo display"


class GeoAccount:
    def __init__(self, hass: HomeAssistant, conf: dict[str, Any], session: Any = None) -> None:
        if session is None:
            from homeassistant.helpers.aiohttp_client import async_get_clientsession

            session = async_get_clientsession(hass)
        self.hass, self.conf = hass, conf
        self.client = GeoClient(session, str(conf["username"]), str(conf["password"]))
        self.reading: geo.GeoReading | None = None
        self.at: float | None = None
        self.error = ""
        self.auth_failed = False
        self.changed: Callable[[], None] | None = None
        self._unsub: Callable[[], None] | None = None
        self._busy = False
        self._stopped = False
        self._next = 0.0
        self._wait = float(geo.POLL_S)

    def age(self, now: float | None = None) -> float | None:
        """How old the reading is: since it was got, or since the display sent it when that is longer ago (#978)."""
        if self.at is None or self.reading is None:
            return None
        got = (time.monotonic() if now is None else now) - self.at
        return got if self.reading.sent is None else max(got, time.time() - self.reading.sent)

    def fresh(self, now: float | None = None) -> bool:
        age = self.age(now)
        return age is not None and age < geo.STALE_S

    def start(self) -> None:
        from homeassistant.helpers.event import async_track_time_interval

        self._unsub = async_track_time_interval(self.hass, self._tick, timedelta(seconds=30))
        self._tick()

    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _tick(self, _now: Any = None) -> None:          # (a callback: on the event loop, where its read can be started)
        if self._busy or self._stopped or self.auth_failed or time.monotonic() < self._next:
            return
        self._busy = True
        self.hass.async_create_background_task(self.poll(), "homepower geo")

    async def poll(self) -> None:
        sid = str(self.conf["system_id"])
        try:
            got = geo.GeoReading()
            geo.live(await self.client.live(sid), got)
            geo.periodic(await self.client.periodic(sid), got)
            self.reading, self.at, self.error, self._wait = got, time.monotonic(), "", float(geo.POLL_S)
            self._next = time.monotonic() + self._wait
        except geo.GeoAuthError as err:
            self.auth_failed, self.error = True, str(err)      # not tried again until the login is saved again
            _LOGGER.warning("geo: %s", err)
        except geo.GeoError as err:
            if self.error != str(err):
                _LOGGER.info("geo: %s", err)
            self.error = str(err)
            self._wait = min(self._wait * 2, geo.BACKOFF_MAX_S)
            self._next = time.monotonic() + self._wait
        finally:
            self._busy = False
        if self.changed is not None and not self._stopped:
            self.changed()

    def supply(self, name: str) -> geo.GeoSupply | None:
        return self.reading.supplies.get(name) if self.reading is not None else None

    def power_w(self) -> tuple[float, float, str] | None:
        now = time.monotonic()
        s = self.supply("electricity")
        age = self.age(now)
        if age is not None and age < geo.STALE_S and s is not None and s.power_w is not None:
            return s.power_w, round(age, 1), NAME
        return None

    def view(self) -> dict[str, Any]:
        return {"username": self.conf.get("username", ""), "system": self.conf.get("name", ""), "online": self.fresh(),
                "error": self.error, "auth_failed": self.auth_failed,
                "supplies": self.reading.view() if self.reading is not None else {}}
