"""Big loads the batteries should not be emptied into (HA-free): EV chargers, heat pumps, immersion heaters.

HomePower's load rules already stop charging or discharging while such a load runs. This finds the power sensors of the
common chargers and heat pumps so the setup check can point out one that no rule covers yet."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

# words in an entity id that name a big, shiftable load (EV chargers by brand, evcc, heat pumps, immersion diverters)
_BIG = re.compile(r"(^|[._])(evcc|zappi|eddi|ohme|wallbox|easee|hypervolt|myenergi|pod_?point|go_?e|go_?e_?charger|andersen|indra|"
                  r"zaptec|openevse|wall_connector|ev_?charger|charge_?point|car_?charger|heat_?pump|ashp|immersion|"
                  r"keba|alfen|altherma|arotherm|ecodan|charger_power_active_import)([._]|$)")      # (the last: OCPP's own default name)
_MODEL = re.compile(r"pulsar_(max|mini)(?=[._]|$)")       # a charger's own name (Wallbox Pulsar Max), not a limit
_TOTAL = re.compile(r"total_power|power_total")            # all phases together (Tesla Wall Connector, go-e): a power, not a counter
_POWER_UNITS = ("W", "kW")
_NOT = re.compile(r"(energy|kwh|total|today|session|cost|limit|max|min|setpoint|target|offered|reactive|factor|export)")


def big_load_sensors(entities: Iterable[tuple[Any, Any, Any]], rules: list[Any] | None) -> list[str]:
    """`entities`: (entity_id, device_class, unit) of the sensors in Home Assistant. Returns the power sensors that look like
    an EV charger or heat pump and are not yet in a load rule (by entity, or by the same device prefix)."""
    covered = {str(r.get("entity") or "") for r in rules or [] if isinstance(r, dict)}
    prefixes = {c.split(".", 1)[-1].rsplit("_", 1)[0] for c in covered if c}
    out = []
    for eid, dclass, unit in entities:
        if not isinstance(eid, str) or not eid.startswith("sensor.") or eid in covered:
            continue
        if dclass not in (None, "power") or unit not in _POWER_UNITS:
            continue
        name = eid.split(".", 1)[1].lower()
        if not _BIG.search(name) or _NOT.search(_TOTAL.sub("power", _MODEL.sub("pulsar", name))):
            continue
        if any(p and name.startswith(p) for p in prefixes):
            continue                     # another sensor of the same charger already has a rule
        out.append(eid)
    return sorted(out)[:5]
