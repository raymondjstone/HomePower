"""The IHD tab's HomeWizard Wi-Fi P1 meters (core/homewizard.py, drivers/homewizard_api.py): each one read every few
seconds on the home network, its readings kept for the sensors (sensor_ihd.py), the panel and the grid reading."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import timedelta

from homeassistant.core import callback

from .core import homewizard as hw
from .drivers.homewizard_api import HomeWizardClient, HwAuthError, tls_context

if TYPE_CHECKING:
    import ssl

    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


class HwMeter:
    """One P1 meter: its settings, its client and its last reading."""

    def __init__(self, conf: dict[str, Any], client: HomeWizardClient) -> None:
        self.conf, self.client = conf, client
        self.reading: hw.HwReading | None = None
        self.at: float | None = None              # monotonic time of the last good reading
        self.sent_at = 0.0                        # monotonic time the smart meter's own time last moved
        self.error = ""
        self.auth_failed = False

    @property
    def id(self) -> str:
        return str(self.conf["serial"])

    @property
    def name(self) -> str:
        return str(self.conf.get("name") or "P1 meter")

    def fresh(self, now: float | None = None) -> bool:
        return self.at is not None and (time.monotonic() if now is None else now) - self.at < hw.STALE_S

    def view(self) -> dict[str, Any]:
        age = None if self.at is None else round(time.monotonic() - self.at, 1)
        return {"id": self.id, "name": self.name, "host": self.conf.get("host", ""), "api": "v2" if self.conf.get("token") else "v1",
                "product": self.conf.get("product_name") or "", "firmware": self.conf.get("firmware") or "",
                "online": self.fresh(), "age_s": age, "error": self.error, "auth_failed": self.auth_failed,
                "reading": self.reading.view() if self.reading is not None else None}


class HomeWizardMeters:
    """Every P1 meter added on the IHD tab."""

    def __init__(self, hass: HomeAssistant, confs: list[dict[str, Any]], session: Any = None) -> None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        self.hass = hass
        self._session = session or async_get_clientsession(hass)
        self._tls: ssl.SSLContext | None = None
        self.meters = [HwMeter(c, HomeWizardClient(self._session, c["host"], c.get("token") or None)) for c in confs]
        self.changed: Callable[[], None] | None = None
        self._unsub: Callable[[], None] | None = None
        self._busy = False
        self._stopped = False

    def start(self) -> None:
        from homeassistant.helpers.event import async_track_time_interval

        self._unsub = async_track_time_interval(self.hass, self._tick, timedelta(seconds=hw.POLL_S))
        self._tick()

    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _tick(self, _now: Any = None) -> None:             # (a callback: on the event loop, where its read can be started)
        if self._busy or self._stopped or not self.meters:
            return                  # (the last round still waiting on a slow meter: not a second one on top)
        self._busy = True
        self.hass.async_create_background_task(self.poll(), "homepower homewizard")

    async def _context(self) -> ssl.SSLContext:
        if self._tls is None:
            self._tls = await self.hass.async_add_executor_job(tls_context)
        return self._tls

    async def poll(self) -> None:
        try:
            if any(m.conf.get("token") for m in self.meters):
                tls = await self._context()
                for m in self.meters:
                    m.client.tls = tls
            await asyncio.gather(*(self._read(m) for m in self.meters if not m.auth_failed))
        finally:
            self._busy = False
        if self.changed is not None and not self._stopped:
            self.changed()

    async def _read(self, m: HwMeter) -> None:
        try:
            got, now = hw.parse(await m.client.measurement()), time.monotonic()
            if got.sent is None or m.reading is None or got.sent != m.reading.sent:
                m.sent_at = now
            elif now - m.sent_at > hw.SAME_S:           # the device answers, with what the smart meter sent long ago (#984)
                raise hw.HwError("the P1 meter answers, but the smart meter has stopped sending it readings: check its cable")
            m.reading, m.at, m.error = got, now, ""
        except HwAuthError as err:
            m.auth_failed, m.error = True, str(err)        # never asked again with a refused token until it is paired again
            _LOGGER.warning("HomeWizard %s: %s", m.name, err)
        except hw.HwError as err:
            if m.error != str(err):
                _LOGGER.info("HomeWizard %s: %s", m.name, err)
            m.error = str(err)

    def power_w(self) -> tuple[float, float, str] | None:
        """The first meter's power now (+ importing), its age in seconds and its name, while fresh."""
        now = time.monotonic()
        for m in self.meters:
            if m.fresh(now) and m.reading is not None and m.reading.power_w is not None and m.at is not None:
                return m.reading.power_w, round(now - m.at, 1), m.name
        return None

    def meter(self, mid: str) -> HwMeter | None:
        return next((m for m in self.meters if m.id == mid), None)

    def view(self) -> list[dict[str, Any]]:
        return [m.view() for m in self.meters]
