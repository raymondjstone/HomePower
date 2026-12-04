"""Download diagnostics from Settings > Devices & Services > HomePower (secrets are redacted)."""
from __future__ import annotations
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .runtime import HomePowerData

REDACT = {"secret_key", "access_key", "host", "sn", "serial", "notify_service", "username", "password"}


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
        "ihd": rd.manager.ihd_view() if isinstance(rd, HomePowerData) else {},
        "view": {k: v for k, v in coord.view().items() if k != "events"},
        "events": [list(e) for e in list(coord._snap.events)[-50:]],
        "plan_notes": coord.last_result.notes,
    }, REDACT)
    return coord.scrub(data, strict=True)        # keys redacted by name above; addresses and serials inside error text too
