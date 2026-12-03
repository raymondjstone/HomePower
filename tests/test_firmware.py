"""Noticing a firmware change (core/firmware.py)."""
from core.firmware import KEEP, FirmwareLog, advice


def test_changes_are_recorded():
    log = FirmwareLog()
    assert log.observe("a", "1.0", "2026-12-01") is None                  # first sighting: only remembered
    assert log.observe("a", "1.0", "2026-12-02") is None
    assert log.observe("a", None, "2026-12-02") is None and log.observe("a", " ", "2026-12-02") is None
    assert log.observe("a", "1.1", "2026-12-03") == ("1.0", "1.1")
    assert log.history["a"] == [["2026-12-03", "1.0", "1.1"]]
    for i in range(KEEP + 3):
        log.observe("a", f"2.{i}", "2026-12-04")
    assert len(log.history["a"]) == KEEP
    back = FirmwareLog(log.dump())
    assert back.seen == log.seen and back.history == log.history
    log.forget("a")
    assert "a" not in log.seen and "a" not in log.history


def test_damaged_and_advice():
    log = FirmwareLog({"seen": {"a": "", "b": "3", "c": 4}, "history": {"b": [["d", "1", "2"], ["bad"], "x"], "c": "x"}})
    assert log.seen == {"b": "3"} and log.history == {"b": [["d", "1", "2"]]}
    assert FirmwareLog({"seen": [], "history": []}).seen == {} and FirmwareLog(None).history == {}
    assert "registers" in advice("anker_modbus") and "local control" in advice("ecoflow_stream") and "Test control" in advice("x")
