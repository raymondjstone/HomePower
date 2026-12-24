"""The README calls HomePower's binary sensors, switches and next cheap period sensor what Home Assistant shows (#779)."""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_entity_names_in_the_readme():
    names = json.loads((ROOT / "custom_components/homepower/translations/en.json").read_text(encoding="utf-8"))["entity"]
    text = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    want = [v["name"] for d in ("binary_sensor", "switch") for v in names[d].values()] + [names["sensor"]["next_cheap"]["name"]]
    assert len(want) >= 7 and [n for n in want if n not in text] == []
