"""Coordinator mixin: recent lightning around the home (#1429), with the Lightning tab switched on in Settings > Backup & loads >
Lightning (off without: nothing is asked).

EUMETSAT's 5-minute satellite pictures (core/lightning.py) are looked for as each is expected, and kept in memory for two hours. The
messages come from them alone. The single strikes of the Blitzortung integration are read from Home Assistant when they are shown,
and never looked at for a message: Blitzortung does not allow that. Where the home is, Home Assistant's own home location, is not sent."""
from __future__ import annotations

import time as _time
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .const import LIGHTNING_KEY, STORAGE_VERSION
from .coord_base import _LOGGER
from .core import lightning as lt, localmap
from .drivers.local_http import err_words, read_capped

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.storage import Store

    from .core.meteoalarm import Point
    from .core.settings import AppSettings

TIMEOUT_S = 30


class LightningMixin:
    if TYPE_CHECKING:    # defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        settings: AppSettings
        _closing: bool
        _restored_sent: set[str]
        _log: Callable[[str, str], None]
        _notify: Callable[[str, str, bool], Awaitable[None]]
        _to_the_end: Callable[[Any], Awaitable[None]]

    def _init_lightning(self) -> None:
        self._lt_slots: list[lt.Slot] = []                   # the pictures of the last two hours, the oldest first
        self._lt_last: float | None = None                   # the newest one's time
        self._lt_asked: float | None = None
        self._lt_misses = 0                                  # looks since then that found no newer one
        self._lt_error = ""
        self._lt_busy = False
        self._lt_home: Point | None = None                   # where the home was for these
        self._lt_told: lt.Told | None = None                 # what the user was told of (kept over a restart)
        self._lt_store: Store[dict[str, Any]] | None = None
        self._lt_outline: tuple[Point, dict[str, Any]] | None = None
        self._lt_place: tuple[Point | None, float] = (None, 0.0)      # the home as last shown, and since when

    def _lt_at(self) -> Point:
        return round(float(self.hass.config.latitude), 3), round(float(self.hass.config.longitude), 3)

    async def _refresh_lightning(self) -> None:
        """Each cycle: read the pictures that are new, and tell the user when lightning is near."""
        if self._lt_busy or self._closing or not self.settings.lightning and self._lt_told is None and not self._lt_slots and self._lt_store is not None:
            return
        self._lt_busy = True
        try:
            await self._lt_load()
            home = self._lt_at()
            if self._lt_home != home or not self.settings.lightning:
                if self._lt_home is not None or not self.settings.lightning:
                    await self._lt_take_down()               # (the home has moved, or it is switched off: what was said is no longer about it)
                self._lt_slots, self._lt_last, self._lt_asked, self._lt_misses, self._lt_error = [], None, None, 0, ""
                self._lt_home = home if self.settings.lightning else None
            if not self.settings.lightning or not lt.seen(home):
                return
            now = _time.time()
            if lt.due(self._lt_asked, self._lt_last, self._lt_misses, now):
                await self._lt_read(home, now)
            self._lt_slots = [s for s in self._lt_slots if s.at + lt.SLOT_S > now - lt.KEEP_S]
            await self._lt_tell(now)
        finally:
            self._lt_busy = False

    async def _lt_load(self) -> None:
        if self._lt_store is not None:
            return
        from homeassistant.helpers.storage import Store

        store: Store[dict[str, Any]] = Store(self.hass, STORAGE_VERSION, LIGHTNING_KEY)
        try:
            self._lt_told = lt.stored(await store.async_load())
        except Exception:  # noqa: BLE001 - a damaged file: it is written again with the next message
            _LOGGER.debug("the kept lightning message could not be read", exc_info=True)
        self._lt_store = store

    async def _lt_set_told(self, told: lt.Told | None) -> None:
        changed, self._lt_told = told != self._lt_told, told
        if changed and self._lt_store is not None and not self._closing:      # (removed meanwhile: its erased file stays erased)
            await self._lt_store.async_save({"told": asdict(told) if told is not None else None})

    async def _lt_read(self, home: Point, now: float) -> None:
        """The pictures not read yet, in order: one that fails is asked for again, so none is passed over unseen."""
        self._lt_asked = now
        self._lt_misses += 1
        try:
            new = lt.newest(await self._lt_fetch(lt.newest_url()))
            box = lt.box(home)
            for at in lt.to_read(self._lt_last, new):
                raw = await self._lt_fetch(lt.picture_url(box, at), at)
                slot = await self.hass.async_add_executor_job(lt.read_picture, raw, box, home, at)      # (off the event loop: a million pixels)
                self._lt_slots.append(slot)
                self._lt_last, self._lt_misses = at, 0
            self._lt_error = ""
        except Exception as err:  # noqa: BLE001 - said in the panel beside what there is; asked again soon
            _LOGGER.debug("the lightning pictures could not be read", exc_info=True)
            self._lt_error = err_words(err)
            self._lt_misses = max(1, self._lt_misses)

    async def _lt_fetch(self, url: str, at: float = 0.0) -> bytes:
        from aiohttp import ClientTimeout
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        async with async_get_clientsession(self.hass).get(url, timeout=ClientTimeout(total=TIMEOUT_S)) as resp:
            if resp.status != 200:
                raise OSError(f"EUMETSAT answered {resp.status}")
            if lt.other_time(resp.headers.get("Warning"), at):
                raise OSError("EUMETSAT sent the picture of another time")      # (taken for the one asked for, old lightning would be new)
            return await read_capped(resp, lt.MAX_BYTES, "EUMETSAT")

    async def _lt_take_down(self) -> None:
        if self._lt_told is not None:
            await self._lt_set_told(None)
            await self._notify(lt.KEY, "", False)

    async def _lt_tell(self, now: float) -> None:
        if self._closing:                                    # (stopped while the pictures were read: what is told now could not be kept, and would be told again, #1455)
            return
        if not self.settings.lightning_notify:
            await self._lt_take_down()
            return
        # (while Home Assistant starts, the phone's notify service may not be there yet: told a little later)
        from homeassistant.core import CoreState          # (here: the tests' stand-in for Home Assistant has none)
        if self.hass.state is not CoreState.running:
            return
        was = self._lt_told
        self._restored_sent.discard(lt.KEY)                  # (told before a restart: not shown nor sent again, #1455. What comes now is news)
        told, say = lt.follow(was, self._lt_slots, self.settings.lightning_km, dt_util.DEFAULT_TIME_ZONE)
        if told is not None and now - told.last > lt.LOST_S:      # no picture for hours: neither near nor over is known
            told, say = None, ("", False)
        if told != was:
            await self._to_the_end(self._lt_say(told, say))

    async def _lt_say(self, told: lt.Told | None, say: lt.Say | None) -> None:
        await self._lt_set_told(told)                        # before sending: a restart half way does not send again
        if say is not None:
            text, raised = say
            if text:                                         # (the log may be shared: not how far and which way)
                self._log("events", f"Lightning seen within {self.settings.lightning_km} km" if raised else text)
            await self._notify(lt.KEY, text, raised)

    def _lt_strikes(self, home: Point, now: float) -> list[list[float]]:
        """The Blitzortung integration's strikes: to be shown only."""
        return lt.strikes([dict(s.attributes) for s in self.hass.states.async_all("geo_location") if s.attributes.get("source") == lt.BLITZ], home, now)

    def lightning_view(self) -> dict[str, Any] | None:
        """The Lightning tab's figures, and the lines in Settings: None while the feature is off."""
        if not self.settings.lightning:
            return None

        def local(at: float | None) -> str | None:
            return dt_util.as_local(dt_util.utc_from_timestamp(at)).isoformat(timespec="seconds") if at is not None else None

        now, home = _time.time(), self._lt_at()
        if self._lt_place[0] != home:
            self._lt_place = (home, now)
        hits = [(s.near.km, s.near.wind, s.at) for s in self._lt_slots if s.near is not None and s.at + lt.SLOT_S > now - 3600]
        near = min(hits, default=None)
        strikes = [s for s in self._lt_strikes(home, now) if s[2] > now - 3600]
        close = min(strikes, key=lambda s: localmap.km_to(home, s[0], s[1]), default=None)
        return {"km": self.settings.lightning_km, "notify": self.settings.lightning_notify, "map_km": lt.MAP_KM, "site": lt.SITE, "blitz_site": lt.BLITZ_SITE,
                "seen": lt.seen(home), "until": local(self._lt_last + lt.SLOT_S if self._lt_last is not None else None), "error": self._lt_error, "asked": local(self._lt_asked),
                "old": self._lt_last is None or now - self._lt_last - lt.SLOT_S > lt.OLD_S,
                "near": None if near is None else {"km": round(near[0]), "wind": near[1], "from": local(near[2]), "to": local(near[2] + lt.SLOT_S)},
                "blitz": bool(self.hass.config_entries.async_entries(lt.BLITZ)), "strikes": len(strikes),
                "strike": None if close is None else {"km": round(localmap.km_to(home, close[0], close[1])), "wind": lt.wind(home, close[0], close[1]), "at": local(close[2])},
                "place": self._lt_place[1],                     # another one: the home is somewhere else (not said where: this may be shared)
                "rev": f"{self._lt_last} {len(strikes)} {strikes[0][2] if strikes else 0}{' sat' if self.settings.map_satellite else ''}"}      # another one: the map is to be asked for again

    async def lightning_map(self, outline: bool) -> dict[str, Any]:
        """What the map shows, in km east and north of the home, with minutes ago: asked for by the tab when it is open."""
        now, home = _time.time(), self._lt_at()

        def placed(rows: list[list[float]]) -> list[list[float]]:
            return [[*(round(v, 1) for v in localmap.offset(home, a, b)), max(0, round((now - t) / 60))] for a, b, t in rows]

        on = self.settings.lightning
        out: dict[str, Any] = {"flashes": placed(lt.latest_cells(self._lt_slots)) if on else [], "strikes": placed(self._lt_strikes(home, now)) if on else []}
        if self.settings.map_satellite:
            out["at"] = home                                  # (the picture's squares are found by it, #1459)
        if outline:
            if self._lt_outline is None or self._lt_outline[0] != home:
                self._lt_outline = (home, await self.hass.async_add_executor_job(lt.outline, home))
            out["outline"] = self._lt_outline[1]
        return out
