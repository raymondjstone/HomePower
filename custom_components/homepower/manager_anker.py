"""The Anker app's schedules on the Schedules and Plan tabs (#554): the login, reading them at every start and every half hour, and what
the panel shows; and the schedule changed from there (#613). What HomePower sends to a battery itself does not
depend on any of this."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .core import anker_app as app
from .core.serde import ValidationError
from .drivers.anker_cloud import AnkerCloud

_LOGGER = logging.getLogger(__name__)
TICK_S = 30


def _client(hass: HomeAssistant, conf: dict[str, Any], on_auth: Callable[[dict[str, Any]], None]) -> AnkerCloud:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    server = conf["server"] if str(conf.get("server")) in app.SERVERS else "eu"
    return AnkerCloud(async_get_clientsession(hass), str(conf["username"]), str(conf["password"]), server=server,
                      country=hass.config.country or ("US" if server == "com" else "GB"),
                      offset_s=int((dt_util.now().utcoffset() or timedelta()).total_seconds()),
                      auth=conf["auth"] if isinstance(conf.get("auth"), dict) else None, on_auth=on_auth)


class AnkerSchedules:
    """Reads the account's schedules now and then, and when asked."""

    def __init__(self, hass: HomeAssistant, conf: dict[str, Any]) -> None:
        self.hass, self.conf = hass, conf
        self.client = _client(hass, conf, self._keep_auth)
        # what was read before the restart, shown until it is read again (#557)
        last = conf["last"] if isinstance(conf.get("last"), dict) else {}
        self.sites: list[app.Site] = app.unpack(last.get("sites"))
        self.read_at: datetime | None = dt_util.parse_datetime(str(last.get("at"))) if self.sites else None
        self.changed: Callable[[], None] | None = None
        self.keep: Callable[[], Coroutine[Any, Any, None]] | None = None          # saves the login's token
        self.error = ""
        self.auth_failed = False
        self._unsub: Callable[[], None] | None = None
        self._stopped = False
        self._tried = False                       # has a read worked or failed since the start?
        self._lock = asyncio.Lock()
        self._next = self._read = -1e18           # monotonic times: of the next read, and of the last good one

    def _keep_auth(self, auth: dict[str, Any]) -> None:
        self.conf["auth"] = dict(auth)
        self._save()

    def _save(self) -> None:
        if self.keep is not None and not self._stopped:
            self.hass.async_create_task(self.keep())

    def start(self) -> None:
        from homeassistant.helpers.event import async_track_time_interval

        self._unsub = async_track_time_interval(self.hass, self._tick, timedelta(seconds=TICK_S))
        self._tick()

    def stop(self) -> None:
        self._stopped = True
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _tick(self, _now: Any = None) -> None:
        if not (self._stopped or self.auth_failed or self._lock.locked() or time.monotonic() < self._next):
            self.hass.async_create_background_task(self.poll(), "homepower anker schedules")

    async def poll(self) -> None:
        """Read the schedules. After a failure the ones read before stay shown, with what went wrong."""
        async with self._lock:
            if self.auth_failed or time.monotonic() - self._read < app.REFRESH_MIN_S:
                return
            try:
                self.sites = await self.client.sites()
                self._tried = True
                self._read = time.monotonic()
                self._next = self._read + app.POLL_S
                self._kept()
            except app.AnkerError as err:
                self.auth_failed = isinstance(err, app.AnkerAuthError)     # (not tried again: Anker blocks repeated failures for a day)
                if self.error != str(err):
                    _LOGGER.log(logging.WARNING if self.auth_failed else logging.INFO, "Anker app schedules: %s", err)
                first, self._tried = not self._tried, True
                self.error, self._next = str(err), time.monotonic() + (app.FIRST_RETRY_S if first else app.RETRY_S)
        self._tell()

    def _kept(self) -> None:
        self.error, self.read_at = "", dt_util.utcnow()
        self.conf["last"] = {"at": self.read_at.isoformat(), "sites": app.pack(self.sites)}
        self._save()

    def _tell(self) -> None:
        if self.changed is not None and not self._stopped:
            self.changed()

    async def write(self, site_id: str, raw: dict[str, Any], limits: dict[str, int], check: bool = False) -> None:
        """Replace a schedule's week (ValidationError, in words, when it cannot be or the cloud did not show it)."""
        async with self._lock:
            site = next((s for s in self.sites if s.site_id == site_id), None)
            if site is None:
                raise ValidationError("that battery is no longer in the Anker account: press Refresh Anker")
            if self.auth_failed:                       # (not tried again with a login refused)
                raise ValidationError(self.error)
            try:
                await self.client.set_week(site, raw, limits, check=check)
                self._kept()
            except ValueError as err:
                raise ValidationError(str(err)) from err
            except app.AnkerError as err:
                self.error, self.auth_failed = str(err), isinstance(err, app.AnkerAuthError)
                self._read = self._next = -1e18        # (it may have been saved all the same: read again at once)
                raise ValidationError(str(err)) from err
            finally:
                self._tell()                           # (it may have been changed in the app: shown as it is now)


    async def write_reserve(self, site_id: str, level: int, on: bool = True, limits: tuple[int | None, int | None] | None = None) -> None:
        """An X1's reserve for power cuts (#788), or a Solarbank's with its switch (#791: `limits`, its charge and discharge
        limits); ValidationError, in words, when it could not be changed."""
        async with self._lock:
            site = next((s for s in self.sites if s.site_id == site_id), None)
            if site is None:
                raise ValidationError("that battery is no longer in the Anker account: press Refresh Anker")
            if self.auth_failed:                       # (not tried again with a login refused)
                raise ValidationError(self.error)
            try:
                await (self.client.set_x1_reserve(site, level) if limits is None else self.client.set_solarbank_reserve(site, level, on, limits))
                self._kept()
            except app.AnkerError as err:
                self.error, self.auth_failed = str(err), isinstance(err, app.AnkerAuthError)
                self._read = self._next = -1e18        # (it may have been saved all the same: read again at once)
                raise ValidationError(str(err)) from err
            finally:
                self._tell()


class AnkerMixin:
    if TYPE_CHECKING:
        hass: HomeAssistant
        devices: dict[str, dict[str, Any]]
        ihd_conf: dict[str, Any]
        anker: AnkerSchedules | None

        async def _save(self) -> None: ...

        def start_ihd(self, only: str | None = None) -> None: ...

    def _anker_conf(self) -> dict[str, Any] | None:
        got = self.ihd_conf.get("anker")
        return got if isinstance(got, dict) and all(got.get(k) and isinstance(got[k], str) for k in ("username", "password")) else None

    def anker_view(self) -> dict[str, Any] | None:
        """For the Schedules and Plan tabs; None in a home with no Anker battery and no Anker login."""
        conf, running = self._anker_conf(), self.anker
        if conf is None and not any(app.is_anker(d) for d in self.devices.values()):
            return None
        server = conf.get("server") if conf else "com" if self.hass.config.country in app.COM_COUNTRIES else "eu"
        out: dict[str, Any] = {"login": conf is not None, "username": conf["username"] if conf else "", "server": server,
                               "error": "", "auth_failed": False, "read_at": None, "batteries": {}, "others": []}
        if running is None:
            return out
        out.update(error=running.error, auth_failed=running.auth_failed, read_at=running.read_at.isoformat() if running.read_at else None)
        now, where = dt_util.now(), app.match(self.devices.values(), running.sites)
        views = [None if s.plan is None else {
            "site_name": s.name, "model": s.model, "x1": s.x1, "mode": s.plan.mode, "custom": s.plan.custom, "week": app.week_view(s.plan),
            "segments": app.segments(s.plan, now, 24, dt_util.DEFAULT_TIME_ZONE),
            "key": f"#{n}", "editable": s.editable, "rates": app.rates_view(s.rate_plan, now.month)} for n, s in enumerate(running.sites)]
        out["batteries"] = {did: {**v, "key": did} for did, n in where.items() if (v := views[n]) is not None}
        # a site whose battery is not in HomePower (or could not be told apart): its schedule, under the app's name for it
        out["others"] = [v for n, v in enumerate(views) if v is not None and v["week"] and n not in where.values()]
        return out

    async def save_anker(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        """Keep the Anker app's login, once it has been used to read the schedules. An empty password keeps the one kept."""
        username, password = str(raw.get("username") or "").strip(), str(raw.get("password") or "")
        old = self._anker_conf()
        if not password and old is not None and old["username"] == username:
            password = old["password"]
        if not username or not password:
            raise ValidationError("enter the email address and password you use in the Anker app")
        conf: dict[str, Any] = {"username": username, "password": password, "server": raw.get("server")}
        if old is not None and (old["username"], old.get("server")) == (username, raw.get("server")) and "last" in old:
            conf["last"] = old["last"]                    # (what was read before stays shown until it is read again)
        try:
            found = await _client(self.hass, conf, lambda auth: conf.update(auth=dict(auth))).sites()
        except app.AnkerError as err:
            raise ValidationError(str(err)) from err
        if not found:
            raise ValidationError("that login works, but its account has no system: check the region, and that it is the account your batteries are in")
        self.ihd_conf["anker"] = conf
        await self._save()
        self.start_ihd("anker")
        return await self.refresh_anker()                 # (with the token just got: shown at once)

    async def refresh_anker(self) -> dict[str, Any] | None:
        if self.anker is None:
            raise ValidationError("no Anker login is kept")
        await self.anker.poll()
        return self.anker_view()

    async def set_anker_week(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        """Replace a battery's schedule in the Anker app, as set on the Schedules tab: key (its battery), was (its week as shown),
        week ([{days, slots: [{start, end, mode, power_w, soc}]}]) and, for an E5000 Pro, mode (custom or self)."""
        if self.anker is None:
            raise ValidationError("no Anker login is kept")
        key, sites = str(raw["key"]), self.anker.sites
        where = app.match(self.devices.values(), sites)
        n = where.get(key)
        if n is None and key.startswith("#") and key[1:].isdecimal() and int(key[1:]) not in where.values():
            n = int(key[1:])
        if n is None or n >= len(sites):
            raise ValidationError("that battery is not in the Anker account: press Refresh Anker")
        if not sites[n].editable:
            raise ValidationError("this schedule can only be changed in the Anker app")
        dev = self.devices.get(key) or {}
        limits = {"charge": int(dev.get("max_charge_w") or app.SLOT_MAX_W), "discharge": int(dev.get("max_discharge_w") or app.SLOT_MAX_W)}
        c = getattr(self, "coordinator", None)            # (Settings > Anker app: the battery's own answer listened for, #637)
        await self.anker.write(sites[n].site_id, raw, limits, bool(c is not None and c.settings.anker_battery_check))
        return self.anker_view()

    async def remove_anker(self) -> dict[str, Any] | None:
        if self._anker_conf() is None:
            raise ValidationError("no Anker login is kept")
        self.ihd_conf.pop("anker", None)
        await self._save()
        self.start_ihd("anker")
        return self.anker_view()
