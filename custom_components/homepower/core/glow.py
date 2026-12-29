"""A Glow display's (Hildebrand Glow IHD / Glow Stick) local MQTT messages (HA-free).

The display can publish the smart meter's readings to a local MQTT broker about every 10 seconds, on
`<prefix>/<device id>/SENSOR/electricitymeter` (prefix "glow" unless changed in the Glow app). The power is the meter's
instantaneous demand in kW: signed, + importing and - exporting, as HomePower reads the grid. -8388.608 kW (the smallest
signed 24-bit number) is the meter's "no reading", not a reading. Format as megakid/ha_hildebrand_glow_ihd_mqtt reads it.
"""
from __future__ import annotations
from typing import Any

import json
import re
from datetime import datetime, timezone

TOPIC = "+/+/SENSOR/electricitymeter"               # any prefix the display was given
TOPIC_ALL = "+/+/SENSOR/+"                           # and its gas meter's (the IHD tab's Glow account, with its MQTT feed on)
_TOPIC_RX = re.compile(r"^[^/]+/([^/]+)/SENSOR/electricitymeter$")
ERROR_KW = -8388.608
MAX_W = 200_000.0                                     # anything bigger is a misread, not a house


STALE_S = 300.0      # a message stamped this long ago is an old one (a retained message handed over on subscribing)


def sent_at(payload: Any) -> datetime | None:
    """When the display sent the reading (the message's own UTC timestamp), or None when it does not say."""
    try:
        data = json.loads(payload) if isinstance(payload, (str, bytes, bytearray)) else payload
        ts = str(data["electricitymeter"]["timestamp"]).strip()
        at = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError, KeyError, AttributeError):
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=timezone.utc)


def counters(payload: Any) -> tuple[float, float] | None:
    """The meter's own cumulative (imported, exported) kWh from one message, when it carries both."""
    try:
        data = json.loads(payload) if isinstance(payload, (str, bytes, bytearray)) else payload
        en = data["electricitymeter"]["energy"]
        imp, exp = float(en["import"]["cumulative"]), float(en["export"]["cumulative"])
    except (TypeError, ValueError, OverflowError, KeyError, AttributeError):
        return None
    ok = all(v == v and 0 <= v < 1e9 for v in (imp, exp))
    return (imp, exp) if ok else None


def device_of(topic: str) -> str | None:
    m = _TOPIC_RX.match(str(topic or ""))
    return m.group(1) if m else None


def parse(payload: Any) -> float | None:
    """The grid power in W (+ importing) from one electricitymeter message, or None when it carries no usable reading."""
    try:
        data = json.loads(payload) if isinstance(payload, (str, bytes, bytearray)) else payload
        power = data["electricitymeter"]["power"]
        kw = float(power["value"])
        unit = str(power.get("units") or "kW").strip().lower()
    except (TypeError, ValueError, OverflowError, KeyError, AttributeError):
        return None
    if kw != kw or abs(kw) == float("inf") or abs(kw - ERROR_KW) < 1e-6:
        return None
    w = kw * {"kw": 1000.0, "w": 1.0, "mw": 1e6}.get(unit, 1000.0)
    return None if abs(w) > MAX_W else w
