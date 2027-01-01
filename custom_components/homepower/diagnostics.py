"""Download diagnostics from Settings > Devices & Services > HomePower (secrets are redacted)."""
from __future__ import annotations
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .runtime import HomePowerData

REDACT = {"secret_key", "access_key", "host", "sn", "serial", "notify_service", "username", "password", "pushover_user", "pushover_token", "token", "hw_tokens", "battery_host", "mac",
          "pushover_device", "notify_routes", "site_name", "device_name", "prefix", "dno_postcode", "warn_place"}      # (notify_routes: notify services, as notify_service, named after their phones' owners; prefix: the Glow topic prefix, #701)


def _ihd(view: dict[str, Any]) -> dict[str, Any]:
    """The IHD tab without what identifies the home: a P1 meter's id is its serial (its MAC address)."""
    octo = view.get("octopus")
    if isinstance(octo, dict):
        octo = {**octo, "account": "**REDACTED**", "meters": [{**m, "device_id": f"meter {n + 1}", "serial": "**REDACTED**", "name": f"meter {n + 1}"}
                                                              for n, m in enumerate(octo.get("meters") or [])]}
    return {**view, "homewizard": [{**m, "id": f"meter {n + 1}"} for n, m in enumerate(view.get("homewizard") or [])], "octopus": octo,
            "tibber": {**view["tibber"], "host": "**REDACTED**"} if isinstance(view.get("tibber"), dict) else None,
            "geo": {**view["geo"], "username": "**REDACTED**", "system": "**REDACTED**"} if isinstance(view.get("geo"), dict) else None}   # (n3rgy's view holds no MAC)


def _view(view: dict[str, Any]) -> dict[str, Any]:
    """The live view without the postcode, and without the power cuts and weather warnings listed for the home, which tell where
    it is (#886, #1358)."""
    cuts, warn = view.get("powercuts"), view.get("warnings")
    return {k: v for k, v in view.items() if k not in ("events", "powercuts", "warnings")} | {
        "powercuts": {k: v for k, v in cuts.items() if k not in ("postcode", "cuts", "near", "all")} if isinstance(cuts, dict) else None,
        "warnings": {k: v for k, v in warn.items() if k not in ("regions", "warnings", "all")} if isinstance(warn, dict) else None}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    rd = getattr(entry, "runtime_data", None)
    coord = rd.coordinator if isinstance(rd, HomePowerData) else None
    if coord is None:
        return {"loaded": False}
    data = async_redact_data({
        "settings": {**entry.options},
        "devices": coord.diagnostics(),
        "meters": list(rd.manager.meters.values()) if isinstance(rd, HomePowerData) else [],
        "sockets": list(rd.manager.sockets.values()) if isinstance(rd, HomePowerData) else [],
        "ihd": _ihd(rd.manager.ihd_view()) if isinstance(rd, HomePowerData) else {},
        "view": _view(coord.view()),
        "events": [list(e) for e in list(coord._snap.events)[-50:]],
        "plan_notes": coord.last_result.notes,
    }, REDACT)
    return coord.scrub(data, strict=True)        # keys redacted by name above; addresses and serials inside error text too
