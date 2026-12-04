"""Tests for clamping HaEntityAdapter number/input_number commands to each entity's max."""
from __future__ import annotations

import asyncio
import sys
import types
from typing import Any

from core.models import Capabilities, DeviceConfig, Desired, Mode


def _load_adapter_cls():
    stub = types.ModuleType("homeassistant.core")
    stub.HomeAssistant = object  # type: ignore[attr-defined]
    saved = {k: sys.modules.get(k) for k in ("homeassistant", "homeassistant.core")}
    sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))
    sys.modules["homeassistant.core"] = sys.modules.get("homeassistant.core") or stub
    try:
        from hp.adapters.ha_entities import HaEntityAdapter

        return HaEntityAdapter
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


class _State:
    def __init__(self, state: str, **attrs: Any) -> None:
        self.state = state
        self.attributes = attrs


def _run_apply(
    states: dict[str, _State],
    entities: dict[str, str],
    desired: Desired,
    caps: Capabilities | None = None,
) -> list[tuple[str, str, dict[str, Any]]]:
    adapter_cls = _load_adapter_cls()
    calls: list[tuple[str, str, dict[str, Any]]] = []
    hass = types.SimpleNamespace(
        states=types.SimpleNamespace(get=states.get),
        services=types.SimpleNamespace(
            async_call=lambda d, s, data, blocking=True: calls.append((d, s, data)) or asyncio.sleep(0)
        ),
    )
    extra = {
        "entities": entities,
        "mode_map": {"auto": "Auto", "charge": "Charge", "discharge": "Discharge", "hold": "Hold"},
        "strategy": "generic",
    }
    cfg = DeviceConfig(
        "x",
        "X",
        "custom",
        caps or Capabilities(5000, 5000, 5000, 10),
        extra=extra,
    )
    asyncio.run(adapter_cls(hass, cfg).apply(desired))
    return calls


def test_set_value_clamps_power_target_and_reserve_to_entity_max() -> None:
    states = {
        "number.w": _State("0", max=2500),
        "number.target": _State("80", max=95),
        "input_number.reserve": _State("10", max=20.0),
        "select.mode": _State("Auto"),
    }
    entities = {
        "set_power": "number.w",
        "target_soc": "number.target",
        "reserve_soc": "input_number.reserve",
        "mode": "select.mode",
    }
    calls = _run_apply(
        states,
        entities,
        Desired(Mode.CHARGE, power_w=3000, target_soc=100, reserve_soc=30),
    )
    by_eid = {data["entity_id"]: (domain, service, data["value"]) for domain, service, data in calls if service == "set_value"}
    assert by_eid == {
        "number.w": ("number", "set_value", 2500),
        "number.target": ("number", "set_value", 95),
        "input_number.reserve": ("input_number", "set_value", 20),
    }


def test_values_at_or_below_entity_max_are_unchanged() -> None:
    states = {
        "number.w": _State("0", max=3000),
        "number.target": _State("80", max=95),
        "select.mode": _State("Auto"),
    }
    entities = {"set_power": "number.w", "target_soc": "number.target", "mode": "select.mode"}
    calls_at = _run_apply(states, entities, Desired(Mode.DISCHARGE, power_w=3000, target_soc=95))
    vals_at = {data["entity_id"]: data["value"] for _, s, data in calls_at if s == "set_value"}
    assert vals_at == {"number.w": 3000, "number.target": 95}

    calls_below = _run_apply(states, entities, Desired(Mode.DISCHARGE, power_w=1200, target_soc=80))
    vals_below = {data["entity_id"]: data["value"] for _, s, data in calls_below if s == "set_value"}
    assert vals_below == {"number.w": 1200, "number.target": 80}


def test_kw_power_entity_clamps_in_kw_after_conversion() -> None:
    states = {
        "number.w": _State("1.0", unit_of_measurement="kW", max=2.5),
        "select.mode": _State("Auto"),
    }
    entities = {"set_power": "number.w", "mode": "select.mode"}
    calls = _run_apply(states, entities, Desired(Mode.CHARGE, power_w=3200))
    assert calls[0] == ("number", "set_value", {"entity_id": "number.w", "value": 2.5})


def test_hold_zero_watts_is_never_raised_to_entity_min() -> None:
    states = {
        "number.w": _State("500", min=500, max=3000),
        "select.mode": _State("Auto"),
    }
    entities = {"set_power": "number.w", "mode": "select.mode"}
    calls = _run_apply(states, entities, Desired(Mode.HOLD, power_w=0))
    assert calls[0] == ("number", "set_value", {"entity_id": "number.w", "value": 0})


def test_missing_or_invalid_entity_max_leaves_value_untouched() -> None:
    entities = {"set_power": "number.w", "mode": "select.mode"}
    for attrs in (
        {},
        {"max": None},
        {"max": True},
        {"max": "not-a-number"},
        {"max": float("nan")},
        {"max": float("inf")},
        {"max": -10},
    ):
        states = {"number.w": _State("1000", **attrs), "select.mode": _State("Auto")}
        calls = _run_apply(states, entities, Desired(Mode.CHARGE, power_w=2200))
        assert calls[0] == ("number", "set_value", {"entity_id": "number.w", "value": 2200})

    # Missing entity state altogether
    calls_missing = _run_apply({"select.mode": _State("Auto")}, entities, Desired(Mode.CHARGE, power_w=2200))
    assert calls_missing[0] == ("number", "set_value", {"entity_id": "number.w", "value": 2200})
