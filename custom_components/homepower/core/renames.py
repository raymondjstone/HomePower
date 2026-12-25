"""Swapping a renamed entity's id wherever it is kept (#778). HA-free."""
from __future__ import annotations

import re
from typing import Any


def swap(value: Any, old: str, new: str) -> Any:
    """`value` (text, or lists and dicts of it) with the entity id `old` replaced by `new`: whole ids only, also within a
    comma-separated list, never part of a longer one (sensor.grid is not in sensor.grid_2). The original is not changed."""
    if isinstance(value, str):
        return re.sub(rf"(?<![\w.]){re.escape(old)}(?![\w.])", lambda _m: new, value) if old in value else value
    if isinstance(value, dict):
        return {k: swap(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [swap(v, old, new) for v in value]
    return value
