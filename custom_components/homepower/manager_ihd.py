"""The IHD tab's accounts (in-home displays and the smart-meter data behind them): keeping the Hildebrand Glow login,
starting its account (ihd_glow.py), and taking over from the separate Hildebrand Glow (DCC) integration so the same
sensors (same entity ids, so the Energy dashboard's history carries on) come from HomePower instead.

Part of HomePowerManager (manager.py)."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import logging

from .core import ihd
from .core.serde import ValidationError
from .drivers.glow_api import GlowApiClient, GlowAuthError, GlowError

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import HomePowerCoordinator
    from .ihd_glow import GlowAccount

_LOGGER = logging.getLogger(__name__)
GLOW_DOMAIN = "hildebrandglow_dcc"
GLOW_UID = "glow_"            # HomePower's Glow sensors' unique ids: this before the Glow integration's own


class IhdMixin:
    if TYPE_CHECKING:
        hass: HomeAssistant
        coordinator: HomePowerCoordinator | None
        ihd_conf: dict[str, Any]
        glow: GlowAccount | None
        ihd_gen: int

        async def _save(self) -> None: ...

    def start_ihd(self) -> None:
        """Start the Glow account, if a login is kept."""
        from .ihd_glow import GlowAccount

        self.stop_ihd()
        conf = self.ihd_conf.get("glow")
        if not isinstance(conf, dict) or not conf.get("username") or not conf.get("password"):
            return
        self.glow = GlowAccount(self.hass, conf)
        coord = self.coordinator
        if coord is not None:
            self.glow.changed = coord.async_update_listeners
            coord.glow_local.listener = self.glow.on_mqtt       # the display's MQTT feed (gas too) comes through glow_local
        self.glow.start()

    def stop_ihd(self) -> None:
        if getattr(self, "glow", None) is not None:
            assert self.glow is not None
            self.glow.stop()
            if self.coordinator is not None:
                self.coordinator.glow_local.listener = None
        self.glow = None

    def _entry_id(self) -> str:
        assert self.coordinator is not None and self.coordinator.config_entry is not None
        return self.coordinator.config_entry.entry_id

    def ihd_view(self) -> dict[str, Any]:
        glow = self.glow.view() if self.glow is not None else None
        return {"glow": glow, "glow_integration": self._glow_integration()}

    def _glow_integration(self) -> dict[str, Any] | None:
        """The separate Hildebrand Glow (DCC) integration, if it is set up: what taking over from it would move."""
        try:
            entries = [e for e in self.hass.config_entries.async_entries(GLOW_DOMAIN) if not e.disabled_by]
            return {"title": entries[0].title, "entities": len(self._glow_entities())} if entries else None
        except Exception:  # noqa: BLE001 - only an offer shown in the panel
            _LOGGER.debug("could not look for the Hildebrand Glow (DCC) integration", exc_info=True)
            return None

    def _glow_entities(self) -> list[Any]:
        from homeassistant.helpers import entity_registry as er

        return [e for e in er.async_get(self.hass).entities.values() if e.platform == GLOW_DOMAIN and e.unique_id]

    async def _check_login(self, username: str, password: str) -> None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        try:
            await GlowApiClient(async_get_clientsession(self.hass), username, password).authenticate()
        except GlowAuthError as err:
            raise ValidationError("Hildebrand refused that email address and password (the Bright app's login)") from err
        except GlowError as err:
            raise ValidationError(f"could not reach Hildebrand: {err}") from err

    async def save_glow(self, raw: dict[str, Any]) -> dict[str, Any]:
        """The Glow login (the Bright app's) and whether to use the display's MQTT feed. An empty password keeps the kept one."""
        got = self.ihd_conf.get("glow")
        old: dict[str, Any] = got if isinstance(got, dict) else {}
        username = str(raw.get("username") or "").strip()
        password = str(raw.get("password") or "") or (old.get("password", "") if username.lower() == str(old.get("username", "")).lower() else "")
        prefix = str(raw.get("prefix") or "").strip().strip("/")
        if not username or not password:
            raise ValidationError("enter the email address and password of your Bright app account")
        if prefix and not ihd.valid_prefix(prefix):
            raise ValidationError("the MQTT topic prefix may not hold +, # or spaces")
        await self._check_login(username, password)
        self.ihd_conf["glow"] = {**old, "username": username, "password": password, "mqtt": bool(raw.get("mqtt")), "prefix": prefix}
        await self._save()
        if old and bool(old.get("mqtt")) != bool(raw.get("mqtt")) and self.coordinator is not None:
            # the sensors come from elsewhere (the display's feed or the API): HomePower is reloaded to make them so
            self.stop_ihd()
            self.hass.config_entries.async_schedule_reload(self._entry_id())
        else:
            self.start_ihd()
        return self.ihd_view()

    async def remove_glow(self) -> dict[str, Any]:
        """Forget the login and remove HomePower's Glow sensors (their history stays in Home Assistant)."""
        self.stop_ihd()
        self.ihd_conf.pop("glow", None)
        await self._save()
        from homeassistant.helpers import entity_registry as er

        reg = er.async_get(self.hass)
        from .const import DOMAIN

        for e in list(reg.entities.values()):
            if e.platform == DOMAIN and str(e.unique_id).startswith(GLOW_UID):
                reg.async_remove(e.entity_id)
        from homeassistant.helpers import device_registry as dr

        devices = dr.async_get(self.hass)
        for d in dr.async_entries_for_config_entry(devices, self._entry_id()) if self.coordinator is not None else []:
            if any(dom == DOMAIN and str(i).startswith(GLOW_UID) for dom, i in d.identifiers):
                devices.async_remove_device(d.id)
        self.ihd_gen = getattr(self, "ihd_gen", 0) + 1         # the sensors' lists start again: a new login makes them anew
        if self.coordinator is not None:
            self.coordinator.async_update_listeners()
        return self.ihd_view()

    async def glow_action(self, what: str) -> dict[str, Any]:
        if what not in ("catchup", "clear_cache"):
            raise ValidationError("unknown action")
        if self.glow is None:
            raise ValidationError("no Glow account is set up")
        try:
            return await self.glow.action(what)
        except GlowError as err:
            raise ValidationError(str(err)) from err

    async def glow_takeover(self) -> dict[str, Any]:
        """Take over from the Hildebrand Glow (DCC) integration: its login (and MQTT choice) is kept here, the integration
        is disabled (not deleted: it can be turned back on), its sensors' registry entries are moved to HomePower, and
        HomePower makes the same sensors under them: the same entity ids and settings, so dashboards, automations and the
        Energy dashboard's history carry on. HomePower is reloaded to make them."""
        from homeassistant.config_entries import ConfigEntryDisabler
        from homeassistant.helpers import entity_registry as er

        from .const import DOMAIN

        entries = [e for e in self.hass.config_entries.async_entries(GLOW_DOMAIN) if not e.disabled_by]
        if not entries:
            raise ValidationError("the Hildebrand Glow (DCC) integration is not set up")
        src = entries[0]
        username, password = str(src.data.get("username") or ""), str(src.data.get("password") or "")
        if not username or not password:
            raise ValidationError("the Hildebrand Glow (DCC) integration has no login to take over")
        await self._check_login(username, password)
        moved = {f"{GLOW_UID}{e.unique_id}": e.entity_id for e in self._glow_entities() if e.config_entry_id == src.entry_id}
        await self.hass.config_entries.async_set_disabled_by(src.entry_id, ConfigEntryDisabler.USER)
        reg = er.async_get(self.hass)
        for e in list(reg.entities.values()):      # HomePower's own made before (both were running): the old ids win
            if e.platform == DOMAIN and e.unique_id in moved and e.entity_id != moved[e.unique_id]:
                reg.async_remove(e.entity_id)
                # Home Assistant would give it its old id back when it is made again: forgotten, so the Glow one is used
                getattr(reg, "deleted_entities", {}).pop((e.domain, DOMAIN, e.unique_id), None)
        for e in self._glow_entities():
            if e.config_entry_id == src.entry_id:
                self._move_entity(reg, e.entity_id, f"{GLOW_UID}{e.unique_id}")
        self.ihd_conf["glow"] = {"username": username, "password": password, "mqtt": bool(src.options.get("mqtt_enabled")),
                                 "prefix": str(src.options.get("mqtt_topic_prefix") or ""), "entity_ids": moved}
        await self._save()
        coord = self.coordinator
        if coord is not None:
            self.hass.config_entries.async_schedule_reload(self._entry_id())
        _LOGGER.info("HomePower took over %d sensors from the Hildebrand Glow (DCC) integration", len(moved))
        return {"moved": len(moved)}

    def _move_entity(self, reg: Any, entity_id: str, unique_id: str) -> None:
        """One of the Glow integration's registry entries, moved to HomePower rather than removed, so what the user set
        on it (name, icon, area, display unit, hidden or disabled) stays. (Turning the integration off marked it disabled
        by its config entry: Home Assistant takes that off when it moves to HomePower's.) Removed instead if it cannot be
        moved (still loaded): HomePower then makes it anew, same id."""
        from .const import DOMAIN

        try:
            reg.async_update_entity_platform(entity_id, DOMAIN, new_config_entry_id=self._entry_id(), new_unique_id=unique_id,
                                             new_device_id=None)
        except ValueError:
            _LOGGER.debug("could not move %s to HomePower: removed, made anew", entity_id, exc_info=True)
            reg.async_remove(entity_id)
