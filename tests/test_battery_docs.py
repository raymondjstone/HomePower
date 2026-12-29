"""docs/batteries (#340): a page for every battery in the catalogue (core/profiles.py), each listed in the index."""
import ast
import dataclasses
import os
import re
from pathlib import Path

from core.models import Actual
from core.profiles import PROFILES

DOCS = os.path.join(os.path.dirname(__file__), "..", "docs", "batteries")


def _pages():
    return {f: Path(DOCS, f).read_text(encoding="utf-8") for f in os.listdir(DOCS) if f.endswith(".md") and f != "README.md"}


def test_every_supported_battery_has_its_page():
    pages = _pages()
    for p in PROFILES:
        owners = [f for f, text in pages.items() if f"Profile `{p['id']}`" in text]
        assert len(owners) == 1, f"{p['id']} ({p['label']}): one page in docs/batteries should say Profile `{p['id']}`, found {owners}"


def test_every_page_is_in_the_index_and_its_links_work():
    index = Path(DOCS, "README.md").read_text(encoding="utf-8")
    for f, text in {**_pages(), "README.md": index}.items():
        if f != "README.md":
            assert f"]({f})" in index, f"{f} is not listed in docs/batteries/README.md"
        for link in re.findall(r"\]\(([^)#:]+\.md)\)", text):
            assert os.path.exists(os.path.join(DOCS, link)), f"{f} links to {link}, which is not there"


def test_every_reserve_register_is_on_its_battery_s_page():
    # #1136: "every reading HomePower takes", but the backup reserve (#788) was on none of these
    drivers = os.path.join(os.path.dirname(__file__), "..", "custom_components", "homepower", "drivers")
    pages, seen = _pages(), 0
    for p in PROFILES:
        name = p["driver"]
        if not os.path.exists(os.path.join(drivers, f"{name}.py")):
            continue
        src = Path(drivers, f"{name}.py").read_text(encoding="utf-8")
        found = re.search(r"^    RESERVE = \((\d+),", src, re.MULTILINE) or re.search(r"^RESERVED = (\d+)", src, re.MULTILINE)
        if found:
            seen += 1
            text = next(t for t in pages.values() if f"Profile `{p['id']}`" in t)
            assert f"Holding {found[1]}" in text, f"{p['id']}: its backup reserve, register {found[1]}, is not on its page"
    assert seen >= 6


# not a reading, or only ever on another model of the same driver (an X1's on a Solarbank)
INNER = {"online", "gone", "set_power_top_w", "set_power_step_w", "export_limit_w", "pack_v", "protected", "totals"}


def test_every_reading_a_driver_gives_is_on_its_page():
    # #1138: a field read by the driver and missing on the page (the mode of five inverters, what a battery can take now, ...)
    drivers = os.path.join(os.path.dirname(__file__), "..", "custom_components", "homepower", "drivers")
    file_of = {"anker_modbus": "anker", "ecoflow_stream": "ecoflow", "tesla_powerwall": "powerwall", "apsystems_ezhi": "apsystems"}
    readings, pages, checked = {f.name for f in dataclasses.fields(Actual)} - INNER, _pages(), 0
    for p in PROFILES:
        src = Path(drivers, f"{file_of.get(p['driver'], p['driver'])}.py")
        text = next(t for t in pages.values() if f"Profile `{p['id']}`" in t)
        if not src.exists() or p["id"] == "anker_power_dock":          # (the Dock's page says it is as the Max AC's)
            continue
        given = {k.arg for n in ast.walk(ast.parse(src.read_text(encoding="utf-8"))) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "Actual"
                 for k in n.keywords if k.arg and not (isinstance(k.value, ast.Constant) and k.value.value is None)}
        named = set(re.findall(r"[a-z_0-9]+", " ".join(re.findall(r"`([^`\n]+)`", text))))
        assert not (given & readings) - named, f"{p['id']}: read, but not on its page: {sorted((given & readings) - named)}"
        checked += 1
    assert checked > 25
