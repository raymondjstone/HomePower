"""Coordinator mixin: the power cuts the home's network operator (DNO) lists for its postcode (#886), with Settings > Backup &
loads > Power cuts filled in (an operator, and a postcode or the option to show every cut it lists, #887; off without).

The operator's own list is read (core/powercuts.py) at most once an hour, a failed look included, and at most once a minute with
the Refresh button. When it was last asked is kept over a restart, so restarting does not ask again. The postcode is looked for in
the list here: it is not sent."""
from __future__ import annotations

import time as _time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .const import POWERCUTS_KEY, STORAGE_VERSION
from .coord_base import _LOGGER
from .core import powercuts as pc
from .core.serde import ValidationError
from .drivers.local_http import err_words

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.storage import Store

    from .core.settings import AppSettings

TIMEOUT_S = 30


class PowerCutsMixin:
    if TYPE_CHECKING:    # defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        settings: AppSettings
        _closing: bool

    def _init_powercuts(self) -> None:
        self._pc: dict[str, dict[str, Any]] = {}             # {operator: {asked, received, error, cuts}}
        self._pc_store: Store[dict[str, Any]] | None = None
        self._pc_busy = False
        self._pc_all: tuple[tuple[str, str, float], list[dict[str, Any]]] | None = None      # the whole list as shown, and which one it is

    def _pc_dno(self) -> str:
        """The operator to ask; "" while the feature is off (no operator, or neither a postcode nor every cut wanted)."""
        return self.settings.dno if self.settings.dno_postcode or self.settings.dno_all else ""

    def _pc_last(self) -> float | None:
        """When any operator was last asked."""
        return max((r["asked"] for r in self._pc.values()), default=None)

    async def _refresh_powercuts(self, manual: bool = False) -> None:
        """Each cycle: ask the operator when an hour has passed. `manual`: the Refresh button, when a minute has."""
        dno = self._pc_dno()
        if not dno:
            if manual:
                raise ValidationError("save your network operator first, with your postcode or the option to show every cut")
            return
        if self._pc_busy:
            if manual:
                raise ValidationError("the list of power cuts is already being read")
            return
        self._pc_busy = True
        try:
            if self._pc_store is None:
                from homeassistant.helpers.storage import Store

                store: Store[dict[str, Any]] = Store(self.hass, STORAGE_VERSION, POWERCUTS_KEY)
                try:
                    self._pc = pc.stored(await store.async_load())
                except Exception:  # noqa: BLE001 - a damaged file: the list is simply read again
                    _LOGGER.debug("the kept power cuts could not be read", exc_info=True)
                self._pc_store = store
            now = _time.time()
            if manual:
                if (wait := pc.wait_s(self._pc_last(), now, pc.MANUAL_S)) > 0:
                    raise ValidationError(f"the list was asked for less than a minute ago: try again in {int(wait) + 1} s")
            elif pc.wait_s(self._pc[dno]["asked"] if dno in self._pc else None, now, pc.AUTO_S) > 0:
                return
            row = self._pc.setdefault(dno, {"asked": now, "received": None, "error": "", "cuts": []})
            row["asked"] = now
            await self._pc_store.async_save(self._pc)        # before asking: a restart half way does not ask again
            try:
                pages = await self._pc_fetch(pc.DNOS[dno])
                # (off the event loop: the list can be long, and the time zone is read from a file)
                row["cuts"] = await self.hass.async_add_executor_job(pc.parse, dno, pages)
                row["received"], row["error"] = _time.time(), ""
            except Exception as err:  # noqa: BLE001 - said in the panel beside the last list; asked again in an hour
                _LOGGER.debug("the power cuts could not be read from %s", dno, exc_info=True)
                row["error"] = err_words(err)
            if not self._closing:          # (removed while the operator was answering the button: its erased file stays erased)
                await self._pc_store.async_save(self._pc)
        finally:
            self._pc_busy = False

    async def _pc_fetch(self, dno: pc.Dno) -> list[bytes]:
        """The operator's list; page by page where it is posted for, all of it or nothing (half a list could hide the cut)."""
        from aiohttp import ClientTimeout
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        session, pages = async_get_clientsession(self.hass), []
        for n in range(1, pc.MAX_PAGES + 1):
            body = dno.body.replace("{PAGE}", str(n)).encode() if dno.body else None
            async with session.request("POST" if body else "GET", dno.url, data=body, headers=dno.headers, timeout=ClientTimeout(total=TIMEOUT_S)) as resp:
                if resp.status != 200:
                    raise OSError(f"{dno.name} answered {resp.status}")
                raw = await resp.read()
            pages.append(raw)
            if body is None or not pc.sp_count(raw):
                return pages
        raise OSError(f"{dno.name}'s list does not end")

    async def powercuts_refresh(self) -> dict[str, Any] | None:
        """The Refresh button: the list read now, and the view of it."""
        await self._refresh_powercuts(manual=True)
        return self.powercuts_view()

    def powercuts_view(self) -> dict[str, Any] | None:
        """The Power cuts tab, and the lines in Settings: None while the feature is off."""
        dno = self._pc_dno()
        if not dno:
            return None

        def local(at: Any) -> str | None:
            if isinstance(at, str) and len(at) == 10:
                return at                                    # a day
            when = datetime.fromisoformat(at) if isinstance(at, str) else dt_util.utc_from_timestamp(at) if at is not None else None
            return dt_util.as_local(when).isoformat(timespec="seconds") if when is not None else None

        def shown(c: pc.Cut) -> dict[str, Any]:
            return {**{k: c[k] for k in ("ref", "planned", "state", "where", "customers", "message")},
                    **{k: local(c[k]) for k in ("reported", "start", "fix")}}

        row = self._pc.get(dno) or {"asked": None, "received": None, "error": "", "cuts": []}
        got, last = row["received"], self._pc_last()
        out = {"dno": dno, "name": pc.DNOS[dno].name, "site": pc.DNOS[dno].site, "postcode": self.settings.dno_postcode,
               "received": local(got), "asked": local(row["asked"]), "error": row["error"], "busy": self._pc_busy,
               "next": local(row["asked"] + pc.AUTO_S) if row["asked"] is not None else None,
               "manual_from": local(last + pc.MANUAL_S) if last is not None else None,
               "status": None, "old": False, "total": 0, "cuts": [], "near": [], "near_count": 0,
               "all": None, "part": ""}                          # all: every cut in the list, with the option on; part: only that part of the area is listed and counted
        if got is not None:
            part = self.settings.dno_part
            if self._pc_all is None or self._pc_all[0] != (dno, part, got):      # (made once for each list: a storm's is long, and this runs every cycle)
                self._pc_all = ((dno, part, got), [{**shown(c), "areas": c["areas"]} for c in pc.in_order(pc.in_part(row["cuts"], part))])
            # the count is of the part chosen, also where the list itself is not shown (#1428)
            out.update(old=_time.time() - got > pc.OLD_S, total=len(self._pc_all[1]), part=pc.PARTS[part].name if part else "")
            if self.settings.dno_postcode:
                mine, near = pc.match(row["cuts"], self.settings.dno_postcode)
                out.update(status=pc.status(mine, near), cuts=[shown(c) for c in mine], near=[shown(c) for c in near[:pc.NEAR_SHOWN]], near_count=len(near))
            if self.settings.dno_all:
                out.update(all=self._pc_all[1])
        return out
