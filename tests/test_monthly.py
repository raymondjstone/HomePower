"""The monthly report (core/monthly.py)."""
from core.monthly import month_name, month_report, previous_month, saved_text

LEDGER = {"2026-11-01": {"charged": 10.0, "discharged": 9.0, "cost": 0.7, "value": 2.5, "bought": 0.7},
          "2026-11-02": {"charged": 5.0, "discharged": 4.0, "cost": 0.3, "value": 1.2},
          "2026-12-01": {"charged": 1.0, "discharged": 1.0, "cost": 0.1, "value": 0.3}}
DAILY = {"2026-11-01": {"pv": 4.0, "export": 1.0, "import": 8.0, "import_cheap": 6.0, "import_known": 8.0},
         "2026-11-03": {"pv": 2.0, "pv_used": 1.5, "export": 0.0, "import": 3.0, "import_cheap": 0.0, "import_known": 0.0}}


def test_a_month():
    r = month_report("2026-11", LEDGER, DAILY, 10000)
    assert r["days"] == 3 and r["saved"] == 2.7 and r["bought"] == 0.7 and r["discharged_kwh"] == 13 and r["cycles"] == 1.3
    assert r["import_kwh"] == 11 and r["export_kwh"] == 1 and r["cheap_pct"] == 75 and r["self_use_pct"] == 82
    assert r["text"].startswith("November 2026: the batteries")          # the month by name, never a number read month first
    assert "saved about £2.70" in r["text"] and "75% at the cheap rate" in r["text"] and "82% used at home" in r["text"]


def test_sparse_and_empty():
    r = month_report("2026-12", LEDGER, {}, 0)
    assert r["cycles"] is None and r["self_use_pct"] is None and r["cheap_pct"] is None and "Grid" not in r["text"] and "Solar" not in r["text"]
    assert "cost" not in r["text"]
    assert month_report("2026-10", LEDGER, DAILY, 10000) is None


def test_charging_paid_for_at_prices_below_zero():
    r = month_report("2026-11", {"2026-11-05": {"charged": 4.0, "discharged": 3.0, "cost": -0.2, "value": 0.9, "bought": -0.2}}, {}, 10000)
    assert "were paid £0.20 to charge" in r["text"] and "£-" not in r["text"]


def test_helpers():
    assert previous_month("2026-01-05") == "2025-12" and previous_month("2026-12-01") == "2026-11"


def test_saved_text_never_says_a_negative_saving():
    assert saved_text(1.204, "£") == "saved about £1.20" and saved_text(-0.004, "£") == "saved about £0.00"
    assert saved_text(-0.5, "£") == "cost about £0.50 more than they saved"


def test_month_name():
    assert month_name("2026-01") == "January 2026" and month_name("2025-12") == "December 2025"
    assert month_name("junk") == "junk" and month_name("2026-13") == "2026-13"


def test_a_month_whose_daily_figures_have_aged_out():
    """The daily solar and grid figures are kept for less time than the savings (#743)."""
    from datetime import date, timedelta

    from core.insights import DailyStats
    from core.yearly import MonthArchive

    end = date(2026, 12, 22)
    led = {str(end - timedelta(i)): {"charged": 5.0, "discharged": 4.0, "cost": 0.3, "value": 1.2} for i in range(200)}
    full = {d: {"pv": 6.0, "pv_used": 6.0, "export": 1.0, "import": 10.0, "import_known": 10.0, "import_cheap": 6.0} for d in led}
    left = {d: full[d] for d in sorted(full)[-DailyStats.KEEP_DAYS:]}
    archive = MonthArchive()
    archive.update(["2026-07", "2026-08"], led, full, 10000)
    for month in ("2026-07", "2026-08"):                 # all of its days gone; some of them gone
        r = month_report(month, led, left, 10000, "£", archive.months[month])
        assert r["import_kwh"] == 310 and r["export_kwh"] == 31 and r["pv_kwh"] == 186 and r["cheap_pct"] == 60 and r["self_use_pct"] == 83
        assert r["saved"] == 27.9 and "Grid: 310 kWh in (60% at the cheap rate), 31 kWh out." in r["text"] and "Solar: 186 kWh" in r["text"]
        r = month_report(month, led, left, 10000)        # never kept: no figure, rather than a part of it or 0
        assert r["import_kwh"] is r["export_kwh"] is r["pv_kwh"] is r["cheap_pct"] is None
        assert r["saved"] == 27.9 and "Grid" not in r["text"] and "Solar" not in r["text"]
    r = month_report("2026-09", led, left, 10000, "£", {"import_kwh": 1.0})      # every day still there: as recorded
    assert r["import_kwh"] == 300
    few = {d: full[d] for d in sorted(full)[-20:]}       # a meter added part-way through the month: what it read
    assert month_report("2026-12", led, few, 10000)["import_kwh"] == 200


def test_a_month_is_kept_whole_though_home_assistant_was_off_for_the_next_one():
    """Kept as a day begins: the last day before an outage of a month or more came in after that (#1305)."""
    from core.yearly import MonthArchive

    day = {"charged": 5.0, "discharged": 4.0, "cost": 0.3, "value": 1.3}
    led, archive = {f"2026-11-{d:02}": day for d in range(1, 20)}, MonthArchive()
    archive.update(["2026-10", "2026-11"], led, {}, 10000)
    assert archive.months["2026-11"]["days"] == 19
    led["2026-11-20"] = day                               # the last one, then off until January
    archive = MonthArchive(archive.dump())
    archive.update(["2026-12", "2027-01"], led, {}, 10000)
    assert archive.months["2026-11"]["days"] == 20 and archive.year("2026", "£")["saved"] == 20.0 and len(archive.months) == 1
