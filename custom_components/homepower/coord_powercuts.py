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
from .core import cutnews, localmap, powercuts as pc, sectors as sc
from .core.serde import ValidationError
from .drivers.local_http import err_words, read_capped

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.storage import Store

    from .core.settings import AppSettings

TIMEOUT_S = 30
MAP_KM, MAP_MOST = 300, 1300      # the map's outline reaches at least and at most this far from its middle (Great Britain is some 1,000 km long)
MIDDLE = (54.5, -2.5)   # of Great Britain: for a list with nothing in it to put on the map
SAME_KM = 15            # Home Assistant's own home is the postcode's when it is this near to it


def _local(at: Any) -> str | None:
    """A time as the home's clock has it; a day as it is."""
    if isinstance(at, str) and len(at) == 10:
        return at
    when = datetime.fromisoformat(at) if isinstance(at, str) else dt_util.utc_from_timestamp(at) if at is not None else None
    return dt_util.as_local(when).isoformat(timespec="seconds") if when is not None else None


class PowerCutsMixin:
    if TYPE_CHECKING:    # defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        settings: AppSettings
        _closing: bool
        _restored_sent: set[str]
        _quiet_held: dict[str, tuple[str, bool]]
        _log: Callable[[str, str], None]
        _notify: Callable[[str, str, bool], Awaitable[None]]

    def _init_powercuts(self) -> None:
        self._pc: dict[str, dict[str, Any]] = {}             # {operator: {asked, received, error, cuts}}
        self._pc_store: Store[dict[str, Any]] | None = None
        self._pc_busy = False
        self._pc_all: tuple[tuple[str, str, float], list[dict[str, Any]]] | None = None      # the whole list as shown, and which one it is
        self._pc_placed: tuple[tuple[Any, ...], dict[str, Any]] | None = None      # what the map shows, and of which list
        self._pc_outline: tuple[tuple[Any, ...], dict[str, Any]] | None = None
        self._pc_home: tuple[tuple[Any, ...], tuple[list[pc.Cut], list[pc.Cut]]] | None = None      # those for the postcode and near it, and of which list
        self._pc_told: dict[str, cutnews.Told] = {}          # what the user was told of (#1439), by the message's key ...
        self._pc_told_for = ""                               # ... and the operator and postcode it was for
        self._pc_followed: tuple[Any, ...] | None = None     # the list it was last told from

    def _pc_dno(self) -> str:
        """The operator to ask; "" while the feature is off (no operator, or neither a postcode nor every cut wanted)."""
        return self.settings.dno if self.settings.dno_postcode or self.settings.dno_all else ""

    def _pc_last(self) -> float | None:
        """When any operator was last asked."""
        return max((r["asked"] for r in self._pc.values()), default=None)

    async def _refresh_powercuts(self, manual: bool = False) -> None:
        """Each cycle: ask the operator when an hour has passed. `manual`: the Refresh button, when a minute has."""
        dno = self._pc_dno()
        if not dno and manual:
            raise ValidationError("save your network operator first, with your postcode or the option to show every cut")
        if not dno and not self._pc_told:
            return
        if self._pc_busy:
            if manual:
                raise ValidationError("the list of power cuts is already being read")
            return
        self._pc_busy = True
        try:
            if not dno:                                      # switched off: what it put up is taken down
                await self._pc_take_down()
                return
            try:
                await self._pc_look(dno, manual)
            finally:
                await self._pc_tell(dno)
        finally:
            self._pc_busy = False

    async def _pc_look(self, dno: str, manual: bool) -> None:
        """Read the list when its time has come."""
        if self._pc_store is None:
            from homeassistant.helpers.storage import Store

            store: Store[dict[str, Any]] = Store(self.hass, STORAGE_VERSION, POWERCUTS_KEY)
            try:
                kept = await store.async_load()
                self._pc = pc.stored(kept)
                self._pc_told, self._pc_told_for = cutnews.stored((kept or {}).get("told")), str((kept or {}).get("told_for") or "")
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
        await self._pc_save()                            # before asking: a restart half way does not ask again
        try:
            pages = await self._pc_fetch(pc.DNOS[dno])
            # (off the event loop: the list can be long, and the time zone is read from a file)
            row["cuts"] = await self.hass.async_add_executor_job(pc.parse, dno, pages)
            row["received"], row["error"] = _time.time(), ""
        except Exception as err:  # noqa: BLE001 - said in the panel beside the last list; asked again in an hour
            _LOGGER.debug("the power cuts could not be read from %s", dno, exc_info=True)
            row["error"] = err_words(err)
        await self._pc_save()

    async def _pc_save(self) -> None:
        if self._pc_store is not None and not self._closing:      # (removed while the operator was answering the button: its erased file stays erased)
            told = {"told": self._pc_told, "told_for": self._pc_told_for} if self._pc_told else {}
            await self._pc_store.async_save({**self._pc, **told})

    def _pc_split(self) -> tuple[list[pc.Cut], list[pc.Cut]]:
        """(the cuts listed for the postcode, the others in its district), looked for again only in another list."""
        dno, home = self._pc_dno(), self.settings.dno_postcode
        row = self._pc.get(dno)
        if not home or row is None or row["received"] is None:
            return [], []
        key = (dno, row["received"], home)
        if self._pc_home is None or self._pc_home[0] != key:
            self._pc_home = (key, pc.match(row["cuts"], home))
        return self._pc_home[1]

    def _pc_mine(self) -> list[pc.Cut]:
        return self._pc_split()[0]

    async def _pc_take_down(self) -> None:
        """Messages switched off, or another postcode: those on screen are taken down, with nothing to say."""
        keys, self._pc_told = list(self._pc_told), {}
        self._pc_followed = None
        if keys:
            await self._pc_save()
        for key in keys:
            await self._notify(key, "", False)

    async def _pc_tell(self, dno: str) -> None:
        """A message when a power cut is listed for the postcode, when its times change and when it is gone (core/cutnews.py)."""
        s, what = self.settings, f"{dno} {self.settings.dno_postcode}"
        on = s.dno_notify and bool(s.dno_postcode)
        if self._pc_told and (not on or self._pc_told_for != what):
            await self._pc_take_down()
        row = self._pc.get(dno)
        from homeassistant.core import CoreState          # (here: the tests' stand-in for Home Assistant has none)
        # (while Home Assistant starts, the phone's notify service may not be there yet: told a little later)
        if not on or self._closing or row is None or row["received"] is None or self.hass.state is not CoreState.running:
            return
        first, mark = self._pc_followed is None, (what, row["received"])
        if self._pc_followed == mark:
            return
        self._pc_followed, self._pc_told_for = mark, what
        before = {k: dict(c) for k, c in self._pc_told.items()}
        news = cutnews.follow(self._pc_told, self._pc_mine(), pc.DNOS[dno].name, dt_util.now(), dt_util.DEFAULT_TIME_ZONE)
        if before != self._pc_told:
            await self._pc_save()                            # before sending: a restart half way does not send again
        for line in news.log:                                # (the log may be shared: not the postcode)
            self._log("events", line)
        for key, text, raised in news.say:
            if raised:
                self._restored_sent.discard(key)             # (news, not the message from before a restart)
            await self._notify(key, text, raised)
        for key, text in news.standing if first else []:     # Home Assistant forgets what is on screen at a restart
            if key not in self._quiet_held:
                self._restored_sent.add(key)                 # (the phone has had it)
            await self._notify(key, text, True)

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
                raw = await read_capped(resp, pc.MAX_BYTES, dno.name)
            pages.append(raw)
            if body is None or not pc.sp_count(raw):
                return pages
        raise OSError(f"{dno.name}'s list does not end")

    async def powercuts_refresh(self) -> dict[str, Any] | None:
        """The Refresh button: the list read now, and the view of it."""
        await self._refresh_powercuts(manual=True)
        return self.powercuts_view()

    def _pc_shown(self, c: pc.Cut) -> dict[str, Any]:
        """A cut as the panel gets it: times as the home's clock has them, and not its postcodes."""
        return {**{k: c[k] for k in ("ref", "planned", "state", "where", "customers", "message")}, **{k: _local(c[k]) for k in ("reported", "start", "fix")}}

    def _pc_place(self, cuts: list[pc.Cut], postcode: str, part: str, every: bool, at: tuple[float, float]) -> dict[str, Any]:
        """Where the home and each cut are, and the shapes of the postcode sectors they are in (reads a file: not for the event loop)."""
        known = sc.read()
        by_code = sc.middle(sc.of_cut([pc.sector(postcode)], [postcode.split(" ")[0]], known), known) if postcode else None
        # Home Assistant knows the home better than its postcode's sector does, unless it is the postcode of another one
        home = at if pc.in_gb(*at) and (by_code is None or localmap.km_to(at, by_code[0], by_code[1]) <= SAME_KM) else (by_code[0], by_code[1]) if by_code else None
        mine, near = pc.match(cuts, postcode) if postcode else ([], [])
        listed = {id(c) for c in [*mine, *near, *(pc.in_part(cuts, part) if every else [])]}      # those the tab shows
        rows = []
        for c in pc.in_order(cuts):
            within = sc.of_cut(c["sectors"], c["areas"], known)
            rows.append((c, within, c["at"] or sc.middle(within, known)))
        spots = [p for _, _, p in rows if p is not None]
        origin = home or ((sum(p[0] for p in spots) / len(spots), sum(p[1] for p in spots) / len(spots)) if spots else MIDDLE)

        def place(lat: float, lon: float) -> list[float]:
            return [round(v, 2) for v in localmap.offset(origin, lat, lon)]
        out = [{**self._pc_shown(c), "areas": c["areas"], "sectors": within, "at": place(*p) if p is not None else None, "rough": c["at"] is None,
                "listed": id(c) in listed} for c, within, p in rows]
        shapes = {s: [[v for p in ring for v in place(*p)] for ring in sc.rings(s, known)] for s in sorted({s for _, within, _ in rows for s in within})}
        far = max((abs(v) for c in out for v in c["at"] or []), default=0.0)
        return {"origin": origin, "home": home is not None, "reach": min(MAP_MOST, max(MAP_KM, 50 * (int(far * 2.2) // 50 + 1))), "cuts": out, "shapes": shapes}

    async def powercuts_map(self) -> dict[str, Any] | None:
        """The map: every cut the operator lists, in km from the home; asked for by the tab when it is open and there is another list."""
        s, dno = self.settings, self._pc_dno()
        row = self._pc.get(dno)
        if not dno or row is None or row["received"] is None:
            return None
        at = (round(float(self.hass.config.latitude), 3), round(float(self.hass.config.longitude), 3))
        key = (dno, row["received"], s.dno_postcode, s.dno_part, s.dno_all, at)
        if self._pc_placed is None or self._pc_placed[0] != key:
            self._pc_placed = (key, await self.hass.async_add_executor_job(self._pc_place, row["cuts"], s.dno_postcode, s.dno_part, s.dno_all, at))
        got = self._pc_placed[1]
        spot = (got["origin"], got["reach"])
        if self._pc_outline is None or self._pc_outline[0] != spot:
            self._pc_outline = (spot, await self.hass.async_add_executor_job(localmap.outline, *spot))
        return {"home": got["home"], "reach": got["reach"], "cuts": got["cuts"], "shapes": got["shapes"], "outline": self._pc_outline[1]}

    def powercuts_view(self) -> dict[str, Any] | None:
        """The Power cuts tab, and the lines in Settings: None while the feature is off."""
        dno = self._pc_dno()
        if not dno:
            return None

        local, shown = _local, self._pc_shown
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
                mine, near = self._pc_split()
                out.update(status=pc.status(mine, near), cuts=[shown(c) for c in mine], near=[shown(c) for c in near[:pc.NEAR_SHOWN]], near_count=len(near))
            if self.settings.dno_all:
                out.update(all=self._pc_all[1])
        return out
