"""Coordinator mixin: the official weather warnings for the home (#1358), with a country picked in Settings > Backup & loads >
Weather warnings (off without). Works as the power cuts do (coord_powercuts.py).

The country's list is read from MeteoAlarm (core/meteoalarm.py) at most once an hour, every half hour with messages on, a failed
look included, and at most once a minute with the Refresh button. When it was last asked, and what the user was told of, are kept
over a restart. Where the home is, Home Assistant's own home location or the place typed in Settings, is looked for in the list here:
it is not sent, nor kept in the file."""
from __future__ import annotations

import time as _time
from dataclasses import asdict
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .const import STORAGE_VERSION, WARNINGS_KEY
from .coord_base import _LOGGER
from .core import meteoalarm as ma
from .core.serde import ValidationError
from .drivers.local_http import err_words

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.storage import Store

    from .core.settings import AppSettings

TIMEOUT_S = 60         # (a country's list can be several MB)
_BRIEF = ("id", "level", "type", "event", "headline", "sender", "updated", "height")


class WeatherWarningsMixin:
    if TYPE_CHECKING:    # defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        settings: AppSettings
        _closing: bool
        _restored_sent: set[str]
        _quiet_held: dict[str, tuple[str, bool]]
        _log: Callable[[str, str], None]
        _notify: Callable[[str, str, bool], Awaitable[None]]

    def _init_warnings(self) -> None:
        self._wx: dict[str, dict[str, Any]] = {}             # {country: {asked, received, error, unread, rows}}
        self._wx_told: dict[str, ma.Told] = {}               # what the user was told of, by the message's key ...
        self._wx_told_for = ""                               # ... and the country it was for
        self._wx_store: Store[dict[str, Any]] | None = None
        self._wx_busy = False
        self._wx_home: tuple[str, ma.Home] | None = None     # the home as found in that country
        self._wx_mine: tuple[tuple[Any, ...], list[ma.Row]] | None = None      # the warnings for it, and of which list
        self._wx_told_at: ma.Point | None = None             # where the home was when the user was last told
        self._wx_red: set[str] = set()                       # the messages that quiet hours do not hold (coord_extras._held_now)
        self._wx_shown = False                               # those told before a restart are back on screen

    def _wx_last(self) -> float | None:
        """When any country's list was last asked for."""
        return max((r["asked"] for r in self._wx.values()), default=None)

    def _wx_gap(self) -> float:
        return ma.NOTIFY_S if self.settings.warn_notify else ma.AUTO_S

    async def _refresh_warnings(self, manual: bool = False) -> None:
        """Each cycle: read the list when its time has come, and tell the user what is new for the home. `manual`: the Refresh
        button, when a minute has passed."""
        country = self.settings.warn_country
        if not country and manual:
            raise ValidationError("pick and save your country first")
        if not country and not self._wx_told or self._closing:
            return
        if self._wx_busy:
            if manual:
                raise ValidationError("the list of weather warnings is already being read")
            return
        self._wx_busy = True
        try:
            if not country:                                  # switched off: what it put up is taken down
                await self._wx_take_down()
                return
            await self._wx_load()
            now = _time.time()
            if manual and (wait := ma.wait_s(self._wx_last(), now, ma.MANUAL_S)) > 0:
                raise ValidationError(f"the list was asked for less than a minute ago: try again in {int(wait) + 1} s")
            asked_for = (country, self.settings.warn_place)
            home = await self._wx_find_home(country)
            if manual or ma.wait_s(self._wx[country]["asked"] if country in self._wx else None, now, self._wx_gap()) <= 0:
                await self._wx_read(country, home)
            await self._wx_match(country, home)
            if (self.settings.warn_country, self.settings.warn_place) == asked_for:      # (changed meanwhile: the next cycle tells, #1364)
                await self._wx_tell(country, home)
        finally:
            self._wx_busy = False

    async def _wx_load(self) -> None:
        if self._wx_store is not None:
            return
        from homeassistant.helpers.storage import Store

        store: Store[dict[str, Any]] = Store(self.hass, STORAGE_VERSION, WARNINGS_KEY)
        try:
            kept = await store.async_load()
            self._wx, self._wx_told = ma.stored(kept)
            self._wx_told_for = str((kept or {}).get("told_for") or "")
        except Exception:  # noqa: BLE001 - a damaged file: the list is simply read again
            _LOGGER.debug("the kept weather warnings could not be read", exc_info=True)
        self._wx_store = store

    async def _wx_save(self) -> None:
        if self._wx_store is not None and not self._closing:      # (removed meanwhile: its erased file stays erased)
            await self._wx_store.async_save({"lists": self._wx, "told": {k: asdict(t) for k, t in self._wx_told.items()}, "told_for": self._wx_told_for})

    async def _wx_find_home(self, country: str) -> ma.Home:
        """The home in the country: the place typed in Settings, else Home Assistant's home location."""
        typed = self.settings.warn_place
        at = ma.place(typed) if typed else (round(float(self.hass.config.latitude), 3), round(float(self.hass.config.longitude), 3))
        if self._wx_home is None or self._wx_home[0] != country or self._wx_home[1].at != at:
            self._wx_home = (country, await self.hass.async_add_executor_job(ma.find_home, country, at))
        return self._wx_home[1]

    async def _wx_read(self, country: str, home: ma.Home) -> None:
        now = _time.time()
        row = self._wx.setdefault(country, {"asked": now, "received": None, "error": "", "unread": 0, "rows": []})
        row["asked"] = now
        await self._wx_save()                                # before asking: a restart half way does not ask again
        language = str(getattr(self.hass.config, "language", "") or "en")
        try:
            raw = await self._wx_fetch(ma.url(country))
            # (off the event loop: a list can be long)
            rows, unread = await self.hass.async_add_executor_job(ma.parse, country, raw, language, now)
            if ma.COUNTRIES[country].short:
                await self._wx_texts(await self.hass.async_add_executor_job(ma.for_home, rows, home), row["rows"], language)
            row.update(rows=rows, unread=unread, received=_time.time(), error="")
        except Exception as err:  # noqa: BLE001 - said in the panel beside the last list; asked again when its time comes
            _LOGGER.debug("the weather warnings could not be read for %s", country, exc_info=True)
            row["error"] = err_words(err)
        await self._wx_save()

    async def _wx_texts(self, mine: list[ma.Row], last: list[ma.Row], language: str) -> None:
        """A short feed has no texts: each warning for the home is read in full, once. One that cannot be is shown as it is."""
        had = {r["id"]: r for r in last if r["sender"]}
        for r in mine[:ma.DETAILS]:
            try:
                if r["id"] in had:
                    r.update({k: had[r["id"]][k] for k in ma.FULL})
                elif r["link"]:
                    r.update(await self.hass.async_add_executor_job(ma.with_text, r, await self._wx_fetch(r["link"]), language))
            except Exception:  # noqa: BLE001 - its level, type and hours are known without
                _LOGGER.debug("a weather warning's text could not be read", exc_info=True)

    async def _wx_fetch(self, url: str) -> bytes:
        from aiohttp import ClientTimeout
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        async with async_get_clientsession(self.hass).get(url, timeout=ClientTimeout(total=TIMEOUT_S)) as resp:
            if resp.status != 200:
                raise OSError(f"MeteoAlarm answered {resp.status}")
            if (resp.content_length or 0) > ma.MAX_BYTES:
                raise OSError("MeteoAlarm's list is too long to read")
            return bytes(await resp.read())

    async def _wx_match(self, country: str, home: ma.Home) -> None:
        """The home's warnings, looked for again only when the list or the home is another."""
        row = self._wx[country]
        key = (country, row["received"], home.at)
        if self._wx_mine is None or self._wx_mine[0] != key:
            self._wx_mine = (key, ma.together(await self.hass.async_add_executor_job(ma.for_home, row["rows"], home)))

    async def _wx_take_down(self) -> None:
        """Messages switched off, or another country: those on screen are taken down, with nothing to say."""
        keys, self._wx_told = list(self._wx_told), {}
        self._wx_red.clear()
        if keys:
            await self._wx_save()
        for key in keys:
            await self._notify(key, "", False)

    async def _wx_tell(self, country: str, home: ma.Home) -> None:
        """A message for a new warning for the home, for one that has changed, and for one withdrawn early (core: follow)."""
        s = self.settings
        if not s.warn_notify or self._wx_told and self._wx_told_for != country:
            await self._wx_take_down()
        row = self._wx[country]
        # (while Home Assistant starts, the phone's notify service may not be there yet: told a little later)
        from homeassistant.core import CoreState          # (here: the tests' stand-in for Home Assistant has none)
        if not s.warn_notify or row["received"] is None or self._wx_mine is None or self.hass.state is not CoreState.running:
            return
        now, before = _time.time(), {k: asdict(t) for k, t in self._wx_told.items()}
        moved = self._wx_told_at not in (None, home.at)
        self._wx_told_for, self._wx_told_at = country, home.at
        news = ma.follow(self._wx_told, [r for r in self._wx_mine[1] if not ma.over(r, now)], {r["id"] for r in row["rows"]}, country, s.warn_level, now,
                         dt_util.DEFAULT_TIME_ZONE, moved, bool(row["unread"]))
        if before != {k: asdict(t) for k, t in self._wx_told.items()}:
            await self._wx_save()                            # before sending: a restart half way does not send again
        for line in news.log:
            self._log("events", line)
        for key, text, raised in news.say:
            if raised and self._wx_told[key].level == 4:
                self._wx_red.add(key)
            else:
                self._wx_red.discard(key)
            if raised:
                self._restored_sent.discard(key)             # (an update after a restart is news, not the message from before it)
            await self._notify(key, text, raised)
        if not self._wx_shown:
            self._wx_shown = True
            for key, text in news.standing:                  # Home Assistant forgets what is on screen at a restart (#1361)
                if key in self._quiet_held:
                    self._restored_sent.discard(key)         # (the phone has an older one, or none: held until the quiet hours end, #1368)
                else:
                    self._restored_sent.add(key)             # (the phone has had it)
                await self._notify(key, text, True)

    async def warnings_refresh(self) -> dict[str, Any] | None:
        """The Refresh button: the list read now, and the view of it."""
        await self._refresh_warnings(manual=True)
        return self.warnings_view()

    def warnings_view(self) -> dict[str, Any] | None:
        """The Weather tab, and the lines in Settings: None while the feature is off."""
        country = self.settings.warn_country
        if not country:
            return None

        def local(at: Any) -> str | None:
            when = datetime.fromisoformat(at) if isinstance(at, str) else dt_util.utc_from_timestamp(at) if at is not None else None
            return dt_util.as_local(when).isoformat(timespec="seconds") if when is not None else None

        now = _time.time()

        def brief(r: ma.Row) -> dict[str, Any]:
            return {**{k: r[k] for k in _BRIEF}, **{k: local(r[k]) for k in ("sent", "onset", "expires")}, "begun": ma.begun(r, now),
                    "where": r["where"][:ma.WHERE_SHOWN], "where_more": max(0, len(r["where"]) - ma.WHERE_SHOWN)}

        row = self._wx.get(country) or {"asked": None, "received": None, "error": "", "unread": 0, "rows": []}
        got, last = row["received"], self._wx_last()
        home = self._wx_home[1] if self._wx_home is not None and self._wx_home[0] == country else None
        out = {"country": country, "name": ma.COUNTRIES[country].name, "site": ma.SITE, "typed": bool(self.settings.warn_place), "day_before": ma.COUNTRIES[country].short,
               "regions": list(home.regions) if home is not None else [], "outside": home is not None and home.outside,
               "received": local(got), "asked": local(row["asked"]), "error": row["error"], "busy": self._wx_busy,
               "next": local(row["asked"] + self._wx_gap()) if row["asked"] is not None else None,
               "manual_from": local(last + ma.MANUAL_S) if last is not None else None,
               "status": None, "level": 0, "old": False, "total": 0, "unread": row["unread"], "warnings": [],
               "all": None, "all_more": 0}                       # every warning in the list, with the option on
        if got is not None:
            standing = [r for r in row["rows"] if not ma.over(r, now)]
            out.update(old=now - got > ma.OLD_S, total=len(standing))
            if home is not None and not home.outside and self._wx_mine is not None and self._wx_mine[0][0] == country:
                mine = ma.in_order([r for r in self._wx_mine[1] if not ma.over(r, now)], now)
                out.update(status=ma.status(mine, now), level=max((r["level"] for r in mine), default=0),
                           warnings=[{**brief(r), **{k: r[k] for k in ("description", "instruction", "impacts", "web")}} for r in mine])
            if self.settings.warn_all:
                out.update(all=[brief(r) for r in ma.in_order(standing, now)[:ma.ALL_SHOWN]], all_more=max(0, len(standing) - ma.ALL_SHOWN))
        return out
