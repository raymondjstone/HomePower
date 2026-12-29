"""Every entity's translation key has a name in strings.json (and the other way round), every icon belongs to one of those
entities, every action has an icon, and every translated error the actions raise has its message."""
import json
import re
from pathlib import Path

C = Path(__file__).parent.parent / "custom_components" / "homepower"


def _load(name):
    return json.loads((C / name).read_text(encoding="utf-8"))


def _sensor_keys(code: str) -> set[str]:
    """The translation keys sensor.py hands out: literal keys, keys passed to the shared base classes, the X1's PV-string
    keys (built from the kind), and the savings / daily-share keys chosen at run time."""
    keys = set(re.findall(r'_attr_translation_key = "(\w+)"', code))
    for a, b in re.findall(r'_attr_translation_key = "(\w+)" if [^\n]* else "(\w+)"', code):
        keys |= {a, b}
    keys |= set(re.findall(r'super\(\).__init__\(coord, entry, device_id, name, "\w+", "(\w+)"\)', code))
    keys |= set(re.findall(r'EnergyTotal\(coord, entry, f?"[^"]+", "(\w+)"', code))
    keys |= set(re.findall(r'MoneyTotal\(coord, entry, MONEY_\w+, "(\w+)"\)', code))
    # Anker's own lifetime totals and the available charge / discharge power: keys built from their names
    keys |= {f"own_total_{k}" for k in re.findall(r'"(\w+)"', re.search(r'ANKER_TOTALS = \(([^)]*)\)', code).group(1))}
    keys |= {f"available_{w}_power" for w in re.findall(r'AvailablePower\(coord, entry, c.device_id, c.name, "(\w+)"\)', code)}
    keys |= set(re.findall(r'DailyShare\(coord, entry, "(\w+)"\)', code))
    if 'f"pv_string_{kind}"' in code:
        keys |= {f"pv_string_{k}" for k in re.findall(r'"(voltage|current|power)": \(SensorDeviceClass', code)}
    return keys


def test_every_entity_is_named_from_strings():
    strings, en = _load("strings.json"), _load("translations/en.json")
    assert strings == en, "translations/en.json must be a copy of strings.json"
    names = strings["entity"]
    sensor, switch = (C / "sensor.py").read_text(encoding="utf-8"), (C / "switch.py").read_text(encoding="utf-8")
    assert "_attr_name" not in sensor and "_attr_name" not in switch, "names come from strings.json, not the code"
    ihd = (C / "sensor_ihd.py").read_text(encoding="utf-8")       # the IHD tab's Glow sensors: "glow_" + each key it adds
    glow = {f"glow_{k}" for k in re.findall(r'add\("(\w+)"', ihd)} | set(re.findall(r'"(glow_\w+)"', ihd))
    glow |= {f"glow_{k}" for k in re.findall(r'kind in \(([^)]*)\)', ihd)[0].replace('"', "").replace(" ", "").split(",")}
    assert "_attr_name" not in ihd
    hwc = (C / "sensor_homewizard.py").read_text(encoding="utf-8")   # the HomeWizard P1 meter's: "hw_" + each figure's key
    hw = {f"hw_{k}" for k in re.findall(r'"(\w+)": r\.', re.search(r"simple = \{([^}]*)\}", hwc).group(1))}
    hw |= {f"hw_{b}_phase" for b in ("power", "voltage", "current") if f'"{b}"' in hwc and 'f"hw_{base}_phase"' in hwc}
    hw |= {f"hw_{w}_tariff" for w in ("import", "export") if f'"{w}_"' in hwc and 'f"hw_{key[:6]}_tariff"' in hwc}
    assert "_attr_name" not in hwc
    occ = (C / "sensor_octopus.py").read_text(encoding="utf-8")     # the Octopus Home Mini's: "octo_" + each key
    octo = {f"octo_{k}" for k in re.findall(r'"(\w+)"', re.search(r"^KEYS = \(([^)]*)\)", occ, re.M).group(1))}
    assert "_attr_name" not in occ and 'f"octo_{key}"' in occ
    n3c = (C / "sensor_n3rgy.py").read_text(encoding="utf-8")       # n3rgy's: "n3rgy_" + each key
    n3 = {f"n3rgy_{k}" for k in re.findall(r'"(\w+)"', re.search(r"^KEYS = \(([^)]*)\)", n3c, re.M).group(1))}
    assert "_attr_name" not in n3c and 'f"n3rgy_{key}"' in n3c
    tbc = (C / "sensor_tibber.py").read_text(encoding="utf-8")      # the Tibber Pulse's: "tibber_" + each key, and per phase
    tb = {f"tibber_{k}" for k in re.findall(r'"(\w+)"', re.search(r"^KEYS = \(([^)]*)\)", tbc, re.M).group(1))} | {"tibber_power_phase"}
    assert "_attr_name" not in tbc and 'f"tibber_{key}"' in tbc and '"tibber_power_phase"' in tbc
    gc = (C / "sensor_geo.py").read_text(encoding="utf-8")          # geo's: "geo_" + each key
    geo = {f"geo_{k}" for k in re.findall(r'"(\w+)"', re.search(r"^KEYS = \(([^)]*)\)", gc, re.M).group(1))}
    assert "_attr_name" not in gc and 'f"geo_{key}"' in gc
    assert _sensor_keys(sensor) | glow | hw | octo | n3 | tb | geo == set(names["sensor"])
    assert set(re.findall(r'^    \("(\w+)", "', switch, re.M)) == set(names["switch"])
    assert all(v.get("name") for p in names.values() for v in p.values())


def test_icons_belong_to_named_entities_and_every_action_has_one():
    icons, names = _load("icons.json"), _load("strings.json")["entity"]
    for platform, keys in icons["entity"].items():
        assert set(keys) <= set(names[platform]), (platform, set(keys) - set(names[platform]))
    assert set(icons["entity"]["switch"]) == set(names["switch"])
    assert set(re.findall(r"^(\w+):", (C / "services.yaml").read_text(encoding="utf-8"), re.M)) == set(icons["services"])


def test_action_errors_are_translated():
    exceptions = _load("strings.json")["exceptions"]
    code = (C / "services.py").read_text(encoding="utf-8")
    used = set(re.findall(r'_error\("(\w+)"', code))
    assert used and used == set(exceptions), (used, set(exceptions))
    assert "ServiceValidationError(f" not in code and "ServiceValidationError(str(" not in code, "every action error is translated"
    for key, v in exceptions.items():        # the placeholders a message names are the ones the code passes
        wanted = set(re.findall(r"{(\w+)}", v["message"]))
        call = re.search(rf'_error\("{key}", [^\n]*', code).group(0)
        passed = set(re.findall(r"(\w+)=", call))
        assert wanted == passed, (key, wanted, passed)


def test_a_deleted_battery_loses_every_sensor_it_had():
    """manager.BATTERY_SENSOR_SUFFIXES (what is removed with a battery) holds every per-battery unique id sensor.py makes:
    one left out stays behind as an orphaned, unavailable entity."""
    import ast

    code = (C / "sensor.py").read_text(encoding="utf-8")
    made = set(re.findall(r'super\(\).__init__\(coord, entry, device_id, name, "(\w+)", ', code))
    made |= {f"available_{w}" for w in re.findall(r'AvailablePower\(coord, entry, c.device_id, c.name, "(\w+)"\)', code)}
    made |= {f"own_total_{k}" for k in ast.literal_eval(re.search(r"ANKER_TOTALS = (\([^)]*\))", code).group(1))}
    made |= {f"pv{i}_{k}" for i in range(1, 9) for k in ("voltage", "current", "power")}       # (PvString: built from the kind)
    tree = ast.parse((C / "manager.py").read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "BATTERY_SENSOR_SUFFIXES")
    listed = set(eval(compile(ast.Expression(node.value), "manager.py", "eval")))      # (literal tuples and two comprehensions)
    assert made, "no per-battery sensors found in sensor.py"
    assert made <= listed, sorted(made - listed)


def test_entity_names_start_with_a_capital():
    """As Home Assistant's own names do: "Energy charged", not "energy charged" (#1037)."""
    names = [v["name"] for d in _load("strings.json")["entity"].values() for v in d.values() if v.get("name")]
    assert len(names) > 40 and [n for n in names if n[0].islower()] == []
