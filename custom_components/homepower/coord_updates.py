"""Coordinator mixin: HomePower's own updates, offered in the panel (#281), with Settings > offer updates on (off by default).

What is newest comes from the project's releases (betas only with Settings > include beta versions, whatever HACS's own
beta option says); the install goes through the update entity HACS made for HomePower, asking it for that exact version.
Home Assistant then needs a restart, which the panel offers. HACS not installed: the panel says where the update is."""
from __future__ import annotations

import asyncio
import time as _time
from typing import TYPE_CHECKING, Any

from .coord_base import _LOGGER
from .core.serde import ValidationError
from .core.versions import newest, parse

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .core.settings import AppSettings

RELEASES_URL = "https://api.github.com/repos/raymondjstone/HomePower/releases?per_page=30"
INSTALL_TIMEOUT_S = 600
FEATURE_INSTALL, FEATURE_VERSION = 1, 2      # UpdateEntityFeature.INSTALL and SPECIFIC_VERSION
STORES = ("marketplace", "hacs")             # whose update entities: the Marketplace (Home Assistant 2026.12 on), else HACS


class UpdatesMixin:
    if TYPE_CHECKING:    # defined on the class this is mixed into: declared for the type checker only
        hass: HomeAssistant
        settings: AppSettings
        _log: Any

    def _init_updates(self) -> None:
        self._releases: list[Any] = []
        self._upd_at, self._upd_busy, self._upd_error = -1e18, False, ""
        self._upd_installing = ""
        self._upd_restart = ""                       # installed, waiting for Home Assistant to restart
        self._upd_etag = ""                          # the list's tag: an unchanged list costs nothing of GitHub's hourly allowance

    async def _refresh_updates(self) -> None:
        """With Settings > offer updates on, every Settings > check every (15 minutes unless set), each cycle and when the
        panel is opened, and at once when switched on: the project's list of releases (#284)."""
        if not self.settings.update_button:
            self._upd_at = -1e18                     # switched off: switched on again, it looks at once (#284)
            return
        if self._upd_busy or _time.monotonic() - self._upd_at < max(1, self.settings.update_check_min) * 60:
            return
        self._upd_busy, self._upd_at = True, _time.monotonic()
        try:
            from aiohttp import ClientTimeout
            from homeassistant.helpers.aiohttp_client import async_get_clientsession

            # asked only "if changed": GitHub does not count an unchanged answer against its 60 an hour (a check every minute)
            head = {"Accept": "application/vnd.github+json", **({"If-None-Match": self._upd_etag} if self._upd_etag else {})}
            async with async_get_clientsession(self.hass).get(RELEASES_URL, timeout=ClientTimeout(total=20), headers=head) as resp:
                if resp.status == 304:
                    self._upd_error = ""
                    return
                if resp.status != 200:
                    raise OSError(f"the release list answered {resp.status}")
                got = await resp.json(content_type=None)
                tag = str((getattr(resp, "headers", None) or {}).get("ETag") or "")
            if not isinstance(got, list):
                raise OSError("the release list was not a list")
            self._releases, self._upd_error, self._upd_etag = got, "", tag
        except Exception as err:  # noqa: BLE001 - only an offer: said in the panel, tried again later
            _LOGGER.debug("update check failed", exc_info=True)
            self._upd_error = str(err) or type(err).__name__
        finally:
            self._upd_busy = False

    def _hacs_entity(self) -> Any:
        """The Marketplace's (or HACS's) update entity for HomePower (its state), or None without either."""
        from homeassistant.helpers import device_registry as dr, entity_registry as er

        devs = dr.async_get(self.hass)
        for e in er.async_get(self.hass).entities.values():
            if e.domain != "update" or e.platform not in STORES:
                continue
            dev = devs.async_get(e.device_id) if e.device_id else None
            names = " ".join(str(x or "") for x in (e.entity_id, e.original_name, e.name, dev and dev.name)).lower().replace(" ", "")
            if "homepower" in names and (st := self.hass.states.get(e.entity_id)) is not None:
                return st
        return None

    def _installed_version(self, st: Any) -> str:
        from . import VERSION

        tag = str(st.attributes.get("installed_version") or "") if st is not None else ""
        return tag if parse(tag) else f"v{VERSION}"

    def update_view(self) -> dict[str, Any] | None:
        """The panel's update strip: None with Settings > offer updates off."""
        s = self.settings
        if not s.update_button:
            return None
        st = self._hacs_entity()
        installed = self._installed_version(st)
        latest = newest(self._releases, installed, s.update_betas)
        feats = int(st.attributes.get("supported_features") or 0) if st is not None else 0
        # an exact version needs SPECIFIC_VERSION; without it HACS installs its own latest, which must be this one
        can = st is not None and bool(feats & FEATURE_INSTALL) and latest is not None and (
            bool(feats & FEATURE_VERSION) or st.attributes.get("latest_version") == latest["version"])
        return {"installed": installed, "latest": latest, "betas": s.update_betas, "hacs": st is not None, "can_install": can,
                "installing": self._upd_installing, "restart": self._upd_restart, "error": self._upd_error,
                "checked": self._upd_at > 0 and not self._upd_error}

    async def install_update(self, version: str) -> dict[str, Any]:
        """Install `version` (the one offered) through HACS's update entity; Home Assistant must restart afterwards."""
        view = self.update_view()
        if view is None:
            raise ValidationError("updates are not offered: switch on Settings > offer HomePower's updates")
        if not view["latest"] or view["latest"]["version"] != version:
            raise ValidationError(f"{version} is not the update on offer")
        if not view["can_install"]:
            raise ValidationError("HACS cannot install it from here: install it from HACS")
        if self._upd_installing:
            raise ValidationError(f"{self._upd_installing} is already being installed")
        st = self._hacs_entity()
        data: dict[str, Any] = {"entity_id": st.entity_id}
        if int(st.attributes.get("supported_features") or 0) & FEATURE_VERSION:
            data["version"] = version
        self._upd_installing = version
        try:
            await asyncio.wait_for(self.hass.services.async_call("update", "install", data, blocking=True), INSTALL_TIMEOUT_S)
        except Exception as err:  # noqa: BLE001 - said in the panel
            raise ValidationError(f"the install failed: {str(err) or type(err).__name__}") from err
        finally:
            self._upd_installing = ""
        self._upd_restart = version
        self._log("update", f"HomePower {version} installed through HACS: restart Home Assistant to use it")
        return self.update_view() or {}
