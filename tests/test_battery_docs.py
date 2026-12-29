"""docs/batteries (#340): a page for every battery in the catalogue (core/profiles.py), each listed in the index."""
import os
from pathlib import Path
import re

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
        found = re.search(r"^    RESERVE = \((\d+),", src, re.M) or re.search(r"^RESERVED = (\d+)", src, re.M)
        if found:
            seen += 1
            text = next(t for t in pages.values() if f"Profile `{p['id']}`" in t)
            assert f"Holding {found[1]}" in text, f"{p['id']}: its backup reserve, register {found[1]}, is not on its page"
    assert seen >= 6
