"""docs/batteries (#340): a page for every battery in the catalogue (core/profiles.py), each listed in the index."""
import os
import re

from core.profiles import PROFILES

DOCS = os.path.join(os.path.dirname(__file__), "..", "docs", "batteries")


def _pages():
    return {f: open(os.path.join(DOCS, f), encoding="utf-8").read() for f in os.listdir(DOCS) if f.endswith(".md") and f != "README.md"}


def test_every_supported_battery_has_its_page():
    pages = _pages()
    for p in PROFILES:
        owners = [f for f, text in pages.items() if f"Profile `{p['id']}`" in text]
        assert len(owners) == 1, f"{p['id']} ({p['label']}): one page in docs/batteries should say Profile `{p['id']}`, found {owners}"


def test_every_page_is_in_the_index_and_its_links_work():
    index = open(os.path.join(DOCS, "README.md"), encoding="utf-8").read()
    for f, text in {**_pages(), "README.md": index}.items():
        if f != "README.md":
            assert f"]({f})" in index, f"{f} is not listed in docs/batteries/README.md"
        for link in re.findall(r"\]\(([^)#:]+\.md)\)", text):
            assert os.path.exists(os.path.join(DOCS, link)), f"{f} links to {link}, which is not there"
