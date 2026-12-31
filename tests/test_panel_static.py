"""The panel is plain JavaScript that cannot run in CI, so check its internal consistency statically."""
import re
from pathlib import Path

FRONTEND = Path(__file__).parent.parent / "custom_components" / "homepower" / "frontend"
# the panel is split over several files that add their methods to one class: check them together
JS = "\n".join(p.read_text(encoding="utf8") for p in sorted(FRONTEND.glob("panel*.js")) + [FRONTEND / "homepower-panel.js"])


def test_every_panel_part_the_main_file_loads_exists_and_parses():
    import shutil
    import subprocess

    main = (FRONTEND / "homepower-panel.js").read_text(encoding="utf8")
    files = re.search(r"const FILES = \[(.*?)\]", main).group(1)
    for part in re.findall(r'"(\w+)"', files):
        assert (FRONTEND / f"panel-{part}.js").exists(), part
    unlisted = {p.name for p in FRONTEND.glob("panel-*.js")} - {"panel-util.js"} - {f"panel-{x}.js" for x in re.findall(r'"(\w+)"', files)}
    assert unlisted == set(), unlisted                      # a part that is never loaded would silently lose its methods
    if shutil.which("node"):
        for p in FRONTEND.glob("*.js"):
            assert subprocess.run(["node", "--check", str(p)], capture_output=True).returncode == 0, p.name


def test_every_called_method_is_defined():
    defined = set(re.findall(r"^\s{2}(?:async |get |set )?(_?\w+)\(", JS, re.M)) | {"constructor"}
    assert set(re.findall(r"this\.(_\w+)\(", JS)) - defined == set()


def test_every_looked_up_element_exists_in_a_template():
    used = set(re.findall(r'getElementById\("([\w-]+)"\)', JS))
    templated = set(re.findall(r'id="([\w-]+)"', JS))
    dynamic = ("e-", "mm-", "c-", "st-", "test-", "dl-", "fn-")
    assert sorted(i for i in used if i not in templated and not i.startswith(dynamic) and i not in ("app", "modal")) == []


def test_every_button_action_has_a_handler():
    handled = set(re.findall(r'case "([\w-]+)":', JS))
    assert sorted(a for a in set(re.findall(r'data-act="([\w-]+)"', JS)) if a not in handled) == []


def test_services_yaml_parses_and_matches_the_translations():
    """hassfest rejects an unparsable services.yaml (an unquoted ': ' in a description is enough)."""
    import json
    import pathlib

    import pytest
    yaml = pytest.importorskip("yaml")
    root = pathlib.Path(__file__).parent.parent / "custom_components" / "homepower"
    services = yaml.safe_load((root / "services.yaml").read_text(encoding="utf8"))
    strings = json.loads((root / "strings.json").read_text(encoding="utf8"))["services"]
    assert set(services) == set(strings), set(services) ^ set(strings)
    texts = json.loads((root / "strings.json").read_text(encoding="utf8"))["selector"]
    for name, spec in services.items():
        fields = spec.get("fields") or {}
        assert set(fields) == set(strings[name].get("fields") or {}), name
        for f, x in fields.items():                    # each explained, not its name said again (#1288), and choices in words
            said = strings[name]["fields"][f]
            assert said["name"] == x["name"] and said["description"].rstrip(".") != said["name"], (name, f)
            if choice := x["selector"].get("select"):
                assert set(texts[choice["translation_key"]]["options"]) == set(choice["options"]), (name, f)
    for name, spec in services.items():
        assert isinstance(spec.get("description"), str) and spec["name"], name


def test_every_setting_a_setup_fix_names_is_a_field_in_settings():
    """A setup check's Fix opens the Settings sub-tab holding the setting it names: each one named must be a field there,
    or the button falls back to the first sub-tab."""
    from core.idle import ENTITY_SETTINGS, PANEL_KEY

    src = (FRONTEND / "panel-settings.js").read_text(encoding="utf8")
    fields = set(re.findall(r'\bk: "(\w+)"', src)) | set(re.findall(r'\bnum\("(\w+)"', src))
    root = FRONTEND.parent
    idle = (root / "core" / "idle.py").read_text(encoding="utf8")
    named = set(re.findall(r', "(\w+)"\)\)\n', idle)) | {PANEL_KEY.get(a, a) for a, _ in ENTITY_SETTINGS}
    named |= set(re.findall(r'"settings", "(\w+)"\)', (root / "coord_reports.py").read_text(encoding="utf8")))
    named |= set(re.findall(r'"(\w+)",\s*(?:cands|f"notify|price\)|"zone\.home")', (root / "coord_advice.py").read_text(encoding="utf8")))
    assert len(named) > 20 and {"rates_entity", "offpeak_start", "export_price", "away_entity", "grid_import_entity"} <= named
    assert named - fields == set()


def test_every_setting_has_a_field_in_settings():
    """A setting added to core/settings.DEFAULTS is also offered on the Settings tab (an optional feature nobody can switch on
    does nothing)."""
    import sys

    sys.path.insert(0, str(FRONTEND.parent))
    from core.settings import DEFAULTS

    settings = (FRONTEND / "panel-settings.js").read_text(encoding="utf8")
    missing = [k for k in DEFAULTS if f'"{k}"' not in settings]
    assert missing == [], missing
