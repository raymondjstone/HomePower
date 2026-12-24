"""The backup reserve of each battery (#788): read for the Inverters tab's cards, and changed from there.

Part of HomePowerManager (manager.py), kept in its own file so each file has one concern. The battery's driver reads and writes it
(core/reserve.py says how); an Anker X1 has it in Anker's cloud alone, and a Solarbank its switch: both are reached with the Anker
login the schedules use."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from .core import anker_app as app
from .core.reserve import Reserve, check
from .core.serde import ValidationError
from .drivers.modbus import describe_failure

if TYPE_CHECKING:
    from .adapters.base import DeviceAdapter
    from .coordinator import HomePowerCoordinator
    from .manager_anker import AnkerSchedules

_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".manager")   # the manager's own logger
READ_S = 20.0
X1_TOP = 80                       # the highest the app's own slider is known to give
X1_LOGIN = "The X1 has its reserve in Anker's cloud only: add your Anker login to see and change it here."
SB_LOGIN = "The battery switches its reserve on and off through Anker's cloud only: add your Anker login to do that here."
SB_NOT_FOUND = "Its reserve is switched on and off through Anker's cloud, where this battery is not found in your account: press Refresh Anker on the Schedules tab."
SB_NOT_TAKEN = "Anker's cloud took the change but the battery does not show it yet: look again in a minute, or check the reserve in the Anker app"
REFUSED = "Anker refused the login kept: enter it again."
SHOWN_TRIES, SHOWN_WAIT_S = 12, 3.0   # a battery's own word after its cloud was told
X1_NOTE = "Saved to your Anker account, as the Anker app does it. Untested on a real X1 so far: check it in the app after a change."
X1_UNREAD = "Anker's cloud has not given the X1's reserve yet: press Refresh Anker on the Schedules tab."


class ReserveMixin:
    if TYPE_CHECKING:
        _adapters: dict[str, tuple[dict[str, Any], DeviceAdapter]]
        anker: AnkerSchedules | None
        coordinator: HomePowerCoordinator | None
        devices: dict[str, dict[str, Any]]

    def _anker_site(self, device_id: str) -> app.Site | None:
        if self.anker is None:
            return None
        n = app.match(self.devices.values(), self.anker.sites).get(device_id)
        return None if n is None else self.anker.sites[n]

    def _reserve_driver(self, device_id: str) -> Any:
        cached = self._adapters.get(device_id)
        return getattr(cached[1], "driver", None) if cached and device_id in self.devices else None

    @staticmethod
    def _is_x1(driver: Any) -> bool:
        return hasattr(driver, "scan") and bool(driver.config.extra.get("house_meter"))

    async def _reserve(self, device_id: str) -> Reserve | None:
        """A battery's reserve, or None when it has none that can be read."""
        driver = self._reserve_driver(device_id)
        if driver is None or not hasattr(driver, "reserve"):
            return None
        if self._is_x1(driver):
            site = self._anker_site(device_id)
            level, login = site.reserve if site is not None else None, self._login()
            return Reserve(level, 0, max(X1_TOP, level or 0), locked=(X1_LOGIN if self.anker is None else REFUSED) if login else X1_UNREAD if level is None else "",
                           note=X1_NOTE if level is not None else "", login=login)
        st = self.coordinator._snap.devices.get(device_id) if self.coordinator else None
        if st is not None and not (st.actual and st.actual.online):
            return None                        # not answering: no burst of reads at it
        got: Reserve | None = await asyncio.wait_for(driver.reserve(), READ_S)
        return self._with_switch(device_id, got) if got is not None and got.on is not None and self._is_solarbank(driver) else got

    def _login(self) -> str:
        """The login to ask for: none kept, or the one kept refused."""
        return "anker" if self.anker is None or self.anker.auth_failed else ""

    @staticmethod
    def _is_solarbank(driver: Any) -> bool:
        return hasattr(driver, "scan") and not driver.config.extra.get("house_meter")

    def _with_switch(self, device_id: str, r: Reserve) -> Reserve:
        """A Solarbank's: its level goes over Modbus, its switch through Anker's cloud (#791), so off it needs the login."""
        login = self._login()
        why = (SB_LOGIN if self.anker is None else REFUSED) if login else SB_NOT_FOUND if self._anker_site(device_id) is None else ""
        if not why:                       # (to be switched on it has to be above the discharge limit)
            return replace(r, can_switch=True, lo=r.lo if r.on else min(r.lo + 1, r.hi))
        return replace(r, note=why, login=login) if r.on else replace(r, locked=why, login=login)

    async def _switch_solarbank(self, device_id: str, driver: Any, level: int, on: bool) -> None:
        site = self._anker_site(device_id)
        assert self.anker is not None and site is not None        # (or it had no switch, and was refused)
        await self.anker.write_reserve(site.site_id, level, on, driver.soc_limits())
        for n in range(SHOWN_TRIES):
            if n:
                await asyncio.sleep(SHOWN_WAIT_S)
            if self._reserve_driver(device_id) is not driver:
                break                      # changed or removed meanwhile: its old connection stays closed (it takes only one)
            try:
                got = await asyncio.wait_for(driver.reserve(), READ_S)
            except Exception:  # noqa: BLE001 - one read missed: the cloud has the change, so it is only looked at again
                continue
            if got is not None and got.on is on:
                if on and got.level != level:                     # (switched on at the level it had before)
                    await driver.set_reserve(level)
                return
        raise ValidationError(SB_NOT_TAKEN)

    def kept_back(self, device_id: str) -> int:
        """The charge (%) a battery's own settings keep back from everyday use, from what was last read; 0 where it is not known."""
        try:
            driver = self._reserve_driver(device_id)
            if self._is_x1(driver):
                site = self._anker_site(device_id)
                return (site.reserve or 0) if site is not None else 0
            return int(driver.kept_back()) if hasattr(driver, "kept_back") else 0
        except Exception:  # noqa: BLE001 - a figure for the page: never stops an update
            _LOGGER.debug("%s: the charge it keeps back is not known", device_id, exc_info=True)
            return 0

    async def reserves(self) -> dict[str, Any]:
        """Every battery's reserve, by battery; one that has none, or does not answer, is left out."""
        async def one(did: str) -> Reserve | None:
            try:
                return await self._reserve(did)
            except Exception:  # noqa: BLE001 - one battery not answering never hides the others
                _LOGGER.debug("%s: its reserve could not be read", did, exc_info=True)
                return None
        ids = list(self.devices)
        return {did: r.view() for did, r in zip(ids, await asyncio.gather(*map(one, ids))) if r is not None}

    async def set_reserve(self, device_id: str, level: Any = None, on: Any = None) -> dict[str, Any]:
        """Change a battery's reserve (admin only), or switch it on or off where it has a switch. Returns it as it is afterwards."""
        driver = self._reserve_driver(device_id)
        try:
            now = await self._reserve(device_id)
            if now is None:
                raise ValueError("The battery is not answering right now, or has no reserve to change, so nothing was changed.")
            n, switch = check(now, level, on)
            if self._is_x1(driver):
                site = self._anker_site(device_id)
                assert self.anker is not None and site is not None            # (or there was no level, and it was locked)
                await self.anker.write_reserve(site.site_id, n)
            elif switch is not None and switch is not now.on and self._is_solarbank(driver):
                await self._switch_solarbank(device_id, driver, n, switch)
            else:
                await driver.set_reserve(n, switch)
        except ValidationError:
            raise
        except ValueError as err:
            raise ValidationError(str(err)) from err
        except Exception as err:  # noqa: BLE001 - the battery or its cloud said no
            raise ValidationError(f"the battery did not accept it: {describe_failure(err)}") from err
        _LOGGER.info("%s: backup reserve set to %s%% from the panel%s", device_id, n, "" if switch is None else " (on)" if switch else " (off)")
        try:
            after = await self._reserve(device_id)
        except Exception:  # noqa: BLE001 - the change itself went through
            after = None
        if self.coordinator:
            await self.coordinator.async_request_refresh()
        return {"reserve": after.view() if after else None}
