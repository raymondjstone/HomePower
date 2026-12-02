"""The automation blueprints (#126), without Home Assistant: each is a blueprint for automations, every `!input` it uses is
declared, its templates parse, and it calls only HomePower services that exist. (A running Home Assistant validates them in
full: tests/ha_harness/e2e_enhancements.py. Home Assistant is not imported here: the unit tests run on its stand-ins.)"""
from pathlib import Path

import pytest
import yaml

try:
    import jinja2
except ImportError:      # the plain unit-test job has no Home Assistant (nor its Jinja): the brackets are checked instead
    jinja2 = None

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted((ROOT / "blueprints" / "automation" / "homepower").glob("*.yaml"))
SERVICES = set(yaml.safe_load((ROOT / "custom_components" / "homepower" / "services.yaml").read_text(encoding="utf-8")))


class _Input(str):
    pass


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor("!input", lambda loader, node: _Input(loader.construct_scalar(node)))


def _walk(v):
    if isinstance(v, dict):
        for x in v.values():
            yield from _walk(x)
    elif isinstance(v, list):
        for x in v:
            yield from _walk(x)
    else:
        yield v


def test_there_are_blueprints():
    assert len(FILES) == 3


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_blueprint_inputs_templates_and_services(path):
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506 - our own loader, SafeLoader based
    bp = data["blueprint"]
    assert bp["domain"] == "automation" and bp["name"].startswith("HomePower - ")
    assert bp["source_url"].endswith(f"/blueprints/automation/homepower/{path.name}")
    declared = set(bp["input"])
    used = {v for v in _walk({k: v for k, v in data.items() if k != "blueprint"}) if isinstance(v, _Input)}
    assert used <= declared, used - declared
    assert data["triggers"] and data["actions"]
    for v in _walk(data):
        if isinstance(v, str) and ("{{" in v or "{%" in v):
            if jinja2 is not None:
                jinja2.Environment().parse(v)
            assert v.count("{{") == v.count("}}") and v.count("{%") == v.count("%}"), v
    calls = {v.split(".", 1)[1] for v in _walk(data["actions"]) if isinstance(v, str) and v.startswith("homepower.")}
    assert calls <= SERVICES, calls
