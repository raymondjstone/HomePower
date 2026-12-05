"""The IHD tab's n3rgy account (core/n3rgy.py, drivers/n3rgy_api.py): the home's electricity and gas half hours from the
DCC, read every half hour (slower after a failure), kept for the sensors (sensor_n3rgy.py) and the panel. Historic data:
never the grid reading."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import logging
import time
from collections.abc import Callable
from datetime import timedelta

from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .core import n3rgy as n3
from .drivers.n3rgy_api import N3rgyClient

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


class N3rgyAccount:
    def __init__(self, hass: HomeAssistant, conf: dict[str, Any], session: Any = None) -> None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        self.hass, self.conf = hass, conf
        self.client = N3rgyClient(session or async_get_clientsession(hass), str(conf["mac"]))
        self.fuels: dict[str, n3.N3Reading | None] = {f: None for f in conf.get("fuels") or n3.FUELS if f in n3.FUELS}
        self.changed: Callable[[], None] | None = None
        self.error = ""
        self.auth_failed = False
        self.read_at: float | None = None             # monotonic time of the last good read
        self._unsub: Callable[[], None] | None = None
        self._busy = False
        self._stopped = False
        self._next = 0.0
        self._wait = float(n3.POLL_S)

    def start(self) -> None:
        from homeassistant.helpers.event import async_track_time_interval

        self._unsub = async_track_time_interval(self.hass, self._tick, timedelta(minutes=1))
        self._tick()

    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _tick(self, _now: Any = None) -> None:         # (a callback: on the event loop, where its read can be started)
        if self._busy or self._stopped or self.auth_failed or not self.fuels or time.monotonic() < self._next:
            return
        self._busy = True
        self.hass.async_create_background_task(self.poll(), "homepower n3rgy")

    async def poll(self) -> None:
        try:
            today = dt_util.start_of_local_day()
            yday, tomorrow = dt_util.start_of_local_day(today - timedelta(hours=12)), dt_util.start_of_local_day(today + timedelta(hours=36))
            utc_today = dt_util.utcnow().date()
            for fuel in list(self.fuels):
                raw = await self.client.consumption(fuel, utc_today - timedelta(days=n3.DAYS_BACK), utc_today + timedelta(days=1))
                self.fuels[fuel] = None if raw is None else n3.reading(n3.values(raw), n3.unit(raw, fuel), yday, today, tomorrow)
            self.error, self._wait, self.read_at = "", float(n3.POLL_S), time.monotonic()
            self._next = time.monotonic() + self._wait
        except n3.N3AuthError as err:
            self.auth_failed, self.error = True, str(err)          # not asked again until it is saved again
            _LOGGER.warning("n3rgy: %s", err)
        except n3.N3Error as err:
            if self.error != str(err):
                _LOGGER.info("n3rgy: %s", err)
            self.error = str(err)
            self._wait = min(self._wait * 2, n3.BACKOFF_MAX_S)
            self._next = time.monotonic() + self._wait
        finally:
            self._busy = False
        if self.changed is not None and not self._stopped:
            self.changed()

    def view(self) -> dict[str, Any]:
        def one(r: n3.N3Reading | None) -> dict[str, Any] | None:
            return None if r is None else {"unit": r.unit, "today": r.today, "yesterday": r.yesterday,
                                           "yesterday_so_far": r.yesterday_so_far, "newest": r.newest,
                                           "newest_at": r.newest_at.isoformat() if r.newest_at else None}
        return {"error": self.error, "auth_failed": self.auth_failed, "read": self.read_at is not None,
                "fuels": {f: one(r) for f, r in self.fuels.items()}}
