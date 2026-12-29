"""The README calls HomePower's binary sensors, switches and next cheap period sensor what Home Assistant shows (#779)."""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_entity_names_in_the_readme():
    names = json.loads((ROOT / "custom_components/homepower/translations/en.json").read_text(encoding="utf-8"))["entity"]
    text = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    want = [v["name"] for d in ("binary_sensor", "switch") for v in names[d].values()] + [names["sensor"]["next_cheap"]["name"]]
    assert len(want) >= 7 and [n for n in want if n not in text] == []


# the words by which the README's Configure tables name each field of the two settings forms (#971)
CONFIGURE = {
    "settings": {
        "import_limit_w": "House import limit", "peak_shaving": "Peak shaving", "export_limit_w": "Export limit", "grid_import_entity": "Grid import",
        "grid_export_entity": "export sensor", "rates_entity": "Rates entity", "offpeak_auto": "Find cheap hours", "price_peak": "Standard and cheap price",
        "price_offpeak": "Standard and cheap price", "offpeak_start": "cheap start", "offpeak_end": "and end", "price_dear": "Peak rate",
        "dear_windows": "peak hours", "forecast_entity": "Solar forecast sensor", "forecast_use_pct": "share of it to use", "backup_reserve_pct": "Backup reserve",
        "storm_entity": "Storm entity", "away_entity": "Away entity", "notify_service": "Notify service"},
    "money": {
        "export_price": "Export price", "export_price_dear": "in the peak hours", "export_price_cheap": "in the cheap hours",
        "export_rates_entity": "export price sensor", "export_discharge": "Discharge to export", "export_keep_pct": "Keep at least",
        "hold_for_dearer": "Hold for dearer hours", "wear_cost": "Wear cost", "event_entity": "Grid event entities", "event_charge_pct": "Charge before an event",
        "paid_import": "Below-zero prices", "dispatch_entity": "dispatching sensor", "carbon_weight": "Carbon (%)", "carbon_entity": "carbon forecast sensor",
        "carbon_online": "ask the National Grid ESO"}}


def test_the_configure_tables_have_every_field():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    part = text[text.index("### Configure options"):text.index("## Entities, services and card")]
    names = [line.split("|")[1] for line in part.splitlines() if line.startswith("| ")]
    steps = json.loads((ROOT / "custom_components/homepower/strings.json").read_text(encoding="utf-8"))["options"]["step"]
    for step, words in CONFIGURE.items():
        assert set(steps[step]["data"]) == set(words), f"{step}: a field was added or removed: put it in the README's table and here"
        assert not [w for w in words.values() if not any(w in n for n in names)]


def test_messages_do_not_name_the_old_batteries_tab():
    # the tab has been called Inverters since #499 (#974)
    old = re.compile(r"\b(?:in|on|open|from|the) Batteries (?:\(Edit|tab\b)")
    said = [f.name for f in (ROOT / "custom_components/homepower").rglob("*") if f.suffix in (".py", ".json", ".js") and f.name not in ("changes.js", "homepower-panel.js")
            and old.search(f.read_text(encoding="utf-8"))]
    assert said == [] and not old.search((ROOT / "README.md").read_text(encoding="utf-8"))
