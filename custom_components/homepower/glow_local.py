"""A Glow display's live smart-meter readings over local MQTT (core/glow.py), through Home Assistant's MQTT integration.

Used by the "glow" grid source while a reading is up to date (FRESH_S), ahead of the Hildebrand cloud sensor, which can run
many minutes late. Nothing is needed from the user but the display publishing to the broker Home Assistant uses; without
the MQTT integration this does nothing.
"""
from __future__ import annotations
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import logging
import time

from datetime import datetime, timezone

from .core.glow import STALE_S, TOPIC_ALL, counters, device_of, parse, sent_at

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
FRESH_S = 60.0          # the display sends every ~10 s: a reading older than this is not the grid now


class GlowLocal:
    def __init__(self) -> None:
        self.w: float | None = None
        self.at: float | None = None          # monotonic time of the last usable reading
        self.device: str | None = None
        self.messages = 0
        self.counts: tuple[float, float] | None = None     # the meter's own cumulative (imported, exported) kWh, last sent
        self._unsub: Callable[[], None] | None = None
        self._tried_at: float | None = None
        self._stopped = False
        self.listener: Callable[[str, Any], None] | None = None     # every message, gas too: the IHD tab's Glow account
        self.others: set[str | None] = set()     # other displays seen on the broker, not followed while this one sends

    def on_message(self, topic: str, payload: Any, now: float | None = None, utc_now: datetime | None = None) -> None:
        w = parse(payload)
        self.messages += 1
        if w is None:
            return
        at = sent_at(payload)
        if at is not None and ((utc_now or datetime.now(timezone.utc)) - at).total_seconds() > STALE_S:
            return             # an old reading (the broker's retained copy, handed over on subscribing): not the grid now
        dev = device_of(topic)
        if self.device is not None and dev != self.device and self.reading(now) is not None:
            # a second display on the broker (another supply): the one followed is kept while it sends, or the grid reading
            # would flip between two meters every few seconds (#330)
            if dev not in self.others:
                self.others.add(dev)
                _LOGGER.info("a second Glow display (%s) publishes to MQTT; the grid reading follows %s", dev, self.device)
            return
        self.w, self.at, self.device = w, time.monotonic() if now is None else now, dev
        self.counts = counters(payload)

    def on_mqtt(self, topic: str, payload: Any) -> None:
        if self.listener is not None:
            try:
                self.listener(topic, payload)
            except Exception:  # noqa: BLE001 - the IHD account's trouble must not stop the grid reading
                _LOGGER.debug("the Glow account could not take an MQTT message", exc_info=True)
        if str(topic).endswith("/electricitymeter"):
            self.on_message(topic, payload)

    def reading(self, now: float | None = None) -> tuple[float, float] | None:
        """(watts, age in seconds) while up to date, else None."""
        if self.w is None or self.at is None:
            return None
        age = (time.monotonic() if now is None else now) - self.at
        return (self.w, age) if age <= FRESH_S else None

    def live_counters(self, now: float | None = None) -> tuple[float, float] | None:
        """The meter's cumulative (imported, exported) kWh while the feed is up to date, else None."""
        return self.counts if self.reading(now) is not None else None

    async def async_start(self, hass: HomeAssistant) -> None:
        """Listen on Home Assistant's MQTT broker, if there is one. Never fails setup."""
        self._tried_at = time.monotonic()
        try:
            if self._stopped or "mqtt" not in hass.config.components:
                return
            from homeassistant.components import mqtt
            from homeassistant.core import callback

            @callback
            def _msg(msg: Any) -> None:
                self.on_mqtt(msg.topic, msg.payload)

            unsub = await mqtt.async_subscribe(hass, TOPIC_ALL, _msg, 0)
            if self.stopped():           # unloaded while the subscription was being made: let it go, or it outlives HomePower
                unsub()
            else:
                self._unsub = unsub
        except Exception:  # noqa: BLE001 - the Glow feed is a convenience: without it the other grid sources are used
            _LOGGER.debug("could not listen for a Glow display's MQTT readings", exc_info=True)

    async def async_ensure(self, hass: HomeAssistant) -> None:
        """Each cycle: start listening once MQTT is there (a broker set up after HomePower), trying at most once a minute."""
        if self._unsub is None and not self._stopped and "mqtt" in hass.config.components \
                and (self._tried_at is None or time.monotonic() - self._tried_at >= 60):
            await self.async_start(hass)

    def stopped(self) -> bool:
        return self._stopped

    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            try:
                self._unsub()
            except Exception:  # noqa: BLE001
                pass
            self._unsub = None
