"""The monthly report (core/monthly.py)."""
from core.monthly import month_report, previous_month, saved_text

LEDGER = {"2026-11-01": {"charged": 10.0, "discharged": 9.0, "cost": 0.7, "value": 2.5, "bought": 0.7},
          "2026-11-02": {"charged": 5.0, "discharged": 4.0, "cost": 0.3, "value": 1.2},
          "2026-12-01": {"charged": 1.0, "discharged": 1.0, "cost": 0.1, "value": 0.3}}
DAILY = {"2026-11-01": {"pv": 4.0, "export": 1.0, "import": 8.0, "import_cheap": 6.0, "import_known": 8.0},
         "2026-11-03": {"pv": 2.0, "pv_used": 1.5, "export": 0.0, "import": 3.0, "import_cheap": 0.0, "import_known": 0.0}}


def test_a_month():
    r = month_report("2026-11", LEDGER, DAILY, 10000)
    assert r["days"] == 3 and r["saved"] == 2.7 and r["bought"] == 0.7 and r["discharged_kwh"] == 13 and r["cycles"] == 1.3
    assert r["import_kwh"] == 11 and r["export_kwh"] == 1 and r["cheap_pct"] == 75 and r["self_use_pct"] == 82
    assert "saved about £2.70" in r["text"] and "75% at the cheap rate" in r["text"] and "82% used at home" in r["text"]


def test_sparse_and_empty():
    r = month_report("2026-12", LEDGER, {}, 0)
    assert r["cycles"] is None and r["self_use_pct"] is None and r["cheap_pct"] is None and "Grid" not in r["text"] and "Solar" not in r["text"]
    assert "cost" not in r["text"]
    assert month_report("2026-10", LEDGER, DAILY, 10000) is None


def test_helpers():
    assert previous_month("2026-01-05") == "2025-12" and previous_month("2026-12-01") == "2026-11"


def test_saved_text_never_says_a_negative_saving():
    assert saved_text(1.204, "£") == "saved about £1.20" and saved_text(-0.004, "£") == "saved about £0.00"
    assert saved_text(-0.5, "£") == "cost about £0.50 more than they saved"
