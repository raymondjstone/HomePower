"""Smart meters (core/meters.py) against junk: settings from a damaged or hand-edited backup, registers a meter garbles,
sensors Home Assistant lists. Nothing may raise anything but ValidationError, and nothing malformed may be kept."""
import random

import pytest

from core import meters as M
from core.serde import ValidationError

_J = [None, "", "x", "grid", "solar", "none", 0, -1, 1.5, float("nan"), float("inf"), True, [], {}, [1], {"a": 1},
      "sensor.a", "A" * 200, "ct1", "ct2"]
_KEYS = ["meter_id", "name", "kind", "connection", "channels", "host", "port", "unit_id", "serial", "key", "entity", "role",
         "invert", "label", "ha_device"]


def _junk(rnd, d=0):
    r = rnd.random()
    if d > 2 or r < .5:
        return rnd.choice(_J)
    if r < .75:
        return [_junk(rnd, d + 1) for _ in range(rnd.randint(0, 4))]
    return {rnd.choice(_KEYS): _junk(rnd, d + 1) for _ in range(rnd.randint(0, 6))}


def _meterish(rnd):
    good = rnd.random() < .5          # half of them nearly right, so some get through and their tidied form is checked
    pick = (lambda ok, *bad: ok if good or rnd.random() < .6 else rnd.choice(bad))
    return {"meter_id": pick("m", "x_1", "", "Bad!", 5), "name": pick("n", "", None, "y" * 90, ["n"]),
            "kind": rnd.choice(list(M.KINDS)) if good else rnd.choice(list(M.KINDS) + ["zz", None]),
            "connection": {"host": pick("1.2.3.4", "", None, 5, ["h"]), "port": pick(502, *_J), "unit_id": pick(1, *_J),
                           "serial": pick("AZVDNSL1234567890", *_J)} if good or rnd.random() < .5 else _junk(rnd),
            "channels": rnd.choice([[{"key": pick(rnd.choice(["ct1", "ct2"]), "ct3", None, ["ct1"]),
                                      "entity": pick(rnd.choice(["sensor.a", "sensor.b"]), "bad id", None, {"e": 1}),
                                      "role": rnd.choice(["grid", "solar", "none", "x", None]), "invert": pick(False, *_J),
                                      "label": pick("L", *_J)} for _ in range(rnd.randint(0, 4))], _junk(rnd)]),
            "ha_device": pick("dev1", *_J)}


def test_meter_settings_from_junk_are_refused_or_tidy():
    rnd = random.Random(7)
    kept = 0
    for _ in range(4000):
        raw = _meterish(rnd) if rnd.random() < .7 else _junk(rnd)
        try:
            m = M.meter_from_dict(raw)
        except ValidationError:
            continue
        kept += 1
        assert M.meter_from_dict(m) == m                               # a tidied meter is tidy
        for k in ("host", "serial"):
            assert isinstance((m.get("connection") or {}).get(k, ""), str)
        assert all(isinstance(c["label"], str) and not c["label"].startswith(("[", "{")) for c in m["channels"])
        assert not str(m.get("ha_device", "")).startswith(("[", "{"))
        vals = {c["key"]: rnd.choice([None, 0.0, -500.0, 1e9, float("nan"), float("inf"), 123.0]) for c in m["channels"]}
        r = M.combine(m, vals, {})
        assert all(v is None or (v == v and abs(v) < 1e7) for v in (r.grid_w, r.solar_w)), (vals, r)
        M.ext_solar([(m, r), (m, None)], [rnd.choice([0.0, 5.0, 2000.0])])
        assert M.not_added([m], [m]) == []
        M.merge_found([m], [{"host": "1.2.3.4", "channels": []}], [m])
    assert kept > 50                                                  # the junk did include good ones


@pytest.mark.parametrize("bad, why", [
    ({"connection": {"host": ["10.0.0.1"]}}, "IP address"),           # a list is not an address (nor its text)
    ({"connection": {"host": "10.0.0.1", "serial": True}}, "serial"),
    ({"connection": "10.0.0.1"}, "connection"),
    ({"channels": ["ct1"]}, "channels are not valid"),
    ({"channels": [{"key": ["ct1"], "role": "grid"}]}, "not a channel"),
])
def test_anker_meter_settings_errors(bad, why):
    with pytest.raises(ValidationError, match=why):
        M.meter_from_dict({"meter_id": "m", "name": "M", "kind": "anker_smart_meter_gen2", "connection": {"host": "10.0.0.1"}, **bad})


def test_entity_meter_settings_errors():
    base = {"meter_id": "m", "name": "M", "kind": "entities"}
    with pytest.raises(ValidationError, match="channels"):
        M.meter_from_dict({**base, "channels": "sensor.a"})
    with pytest.raises(ValidationError, match="device"):
        M.meter_from_dict({**base, "channels": [{"entity": "sensor.a", "role": "grid"}], "ha_device": {"id": 1}})
    with pytest.raises(ValidationError, match="sensor"):
        M.meter_from_dict({**base, "channels": [{"entity": ["sensor.a"], "role": "grid"}]})


def test_meter_registers_from_junk():
    rnd = random.Random(3)
    for _ in range(3000):
        regs = {a: rnd.choice([0, 1, 0x7FFF, 0x8000, 0xFFFF, rnd.randint(0, 0xFFFF)]) for a in range(10620, 10713) if rnd.random() < .97}
        raw, info = M.decode_anker_meter(regs)
        assert set(raw) == {"ct1", "ct2"} and all(v is None or isinstance(v, float) for v in raw.values())
    raw, info = M.decode_anker_meter({})                               # nothing read at all: nothing known
    assert raw == {"ct1": None, "ct2": None} and info["model"] is None and info["firmware"] is None


def test_sensor_lists_from_junk():
    rnd = random.Random(5)
    uids = [None, "", 5, "x-em:0-total_act_power", "x-em:0-a_act_power", "x-em1:1-power_em1", "x-emeter_2-power",
            "x-emeter_9-power", "x-switch:0-power", "e_primary_total_active_power", "ecoflow-api-S-powGetSysGrid"]
    for _ in range(3000):
        sensors = [{"entity_id": f"sensor.s{rnd.randint(0, 5)}", "unique_id": rnd.choice(uids), "name": _junk(rnd),
                    "platform": rnd.choice(["anker_solix_official", "ecoflow_cloud", "x", None]), "device_id": rnd.choice(["d1", "d2", None, ""]),
                    "device_name": _junk(rnd), "device_model": rnd.choice([None, "Smart Meter", "STREAM", 5])} for _ in range(rnd.randint(0, 6))]
        for c in M.shelly_channels(sensors):
            assert c["role"] in M.ROLES
        for f in M.integration_meters(sensors):
            try:
                M.meter_from_dict({**f, "meter_id": "x", "name": f["name"] if isinstance(f["name"], str) and f["name"] else "n"})
            except ValidationError:
                pass
