"""Stored settings that cannot be used are left at their defaults; HomePower still loads (#647)."""
import pytest

from core import settings as S


def test_one_damaged_setting_is_left_at_its_default_and_the_rest_kept():
    cfg = {**S.DEFAULTS, "offline_after_min": "x", "import_limit_w": 4000, "daily_summary_time": "25:00", "event_charge_pct": float("inf")}
    with pytest.raises(Exception):
        S._build(cfg)
    assert S.damaged(cfg) == ["daily_summary_time", "event_charge_pct", "offline_after_min"]
    s = S.build(cfg)
    assert s.engine.import_limit_w == 4000
    assert s.offline_after_min == S.DEFAULTS["offline_after_min"]
    assert S.damaged(S.DEFAULTS) == [] and S.damaged({"not_a_setting": "x"}) == []


def test_settings_damaged_only_together_fall_back_to_the_defaults(monkeypatch):
    real = S._build

    def picky(cfg):
        if cfg.get("import_limit_w") == 4000 and cfg.get("export_limit_w") == 3000:
            raise ValueError("these two together")
        return real(cfg)
    monkeypatch.setattr(S, "_build", picky)
    s = S.build({"import_limit_w": 4000, "export_limit_w": 3000})
    assert s.engine.import_limit_w == S.DEFAULTS["import_limit_w"] and s.engine.export_limit_w is None     # the defaults: it still loads


def test_a_number_or_text_setting_of_the_wrong_type_is_named_and_left_at_its_default():
    # text where a price belongs, a number where an entity belongs, junk load rules: once taken as they were, failing later in
    # every cycle; now each is named and left at its default (#649)
    cfg = {"price_peak": "x", "import_limit_w": "lots", "away_entity": 5.0, "load_rules": "x", "rates_entity": None, "export_price": "0.15"}
    assert S.damaged(cfg) == ["away_entity", "import_limit_w", "load_rules", "price_peak"]
    s = S.build(cfg)
    assert s.price_peak is None and s.engine.import_limit_w == S.DEFAULTS["import_limit_w"] and s.away_entity == ""
    assert s.load_rules == [] and s.rates_entity == "" and s.export_price == 0.15                 # (a number given as text: still a number)
    assert S.build({"load_rules": [{"entity": "sensor.ev", "above_w": "1000"}]}).load_rules == [{"entity": "sensor.ev", "block": "discharge", "above_w": 1000.0}]


def test_the_symbol_of_a_currency():
    assert [S.currency_symbol(c) for c in ("GBP", "eur", "NOK", "CHF", "", None)] == ["£", "€", "kr", "CHF", "£", "£"]


def test_a_symbol_of_letters_stands_apart_from_the_amount():
    from core.monthly import money
    assert [money(-12.3, S.build({"currency": c}).currency) for c in ("£", "kr", "CHF", "")] == ["-£12.30", "-kr\u00a012.30", "-CHF\u00a012.30", "-£12.30"]


def test_only_a_key_that_can_name_an_alert_can_be_silenced():
    from core.alerts import silenceable
    assert silenceable("offline:e") and silenceable("tariffdrift")
    assert not any(silenceable(k) for k in ("", "x", 5, None, "a:" + "b" * 300))
