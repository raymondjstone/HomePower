"""The IHD readers' answer parsers, given junk in every shape: each refuses an answer with its own error (which its reader
shows and backs off on), never another one (which escaped the reader's poll: no error shown, asked again at once)."""
import random

from core import geo, homewizard as hw, n3rgy as n3, octopus as octo, tibber as tb

KEYS = ["power", "watts", "type", "valueAvailable", "totalConsumptionList", "totalConsumption", "commodityType", "currentCostsElec",
        "currentCostsGas", "duration", "energyAmount", "costAmount", "activeTariffList", "systemDetails", "systemId", "name",
        "data", "account", "electricityAgreements", "gasAgreements", "meterPoint", "meters", "smartImportElectricityMeter",
        "deviceId", "mpan", "serialNumber", "smartMeterTelemetry", "demand", "consumption", "readAt", "errors", "message",
        "obtainKryptonToken", "token", "active_power_w", "external", "unit", "value", "timestamp", "values", "primaryValue"]
LEAVES = [None, True, 0, -1, 1.5, "1.5", "x", "", float("nan"), float("inf"), [], {}, "2026-12-06T10:00:00Z", 251206123456,
          "ELECTRICITY", "DAY", "gas_meter", "m3"]
OWN = (geo.GeoError, hw.HwError, n3.N3Error, octo.OctoError, tb.TibberError)


def junk(rng, depth=0):
    r = rng.random()
    if depth < 5 and r < 0.4:
        return {rng.choice(KEYS): junk(rng, depth + 1) for _ in range(rng.randint(0, 6))}
    if depth < 5 and r < 0.6:
        return [junk(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    return rng.choice(LEAVES)


PARSERS = [geo.token, geo.systems, lambda r: geo.live(r, geo.GeoReading()), lambda r: geo.periodic(r, geo.GeoReading()),
           hw.parse, hw.device_info, n3.values, lambda r: n3.unit(r, "electricity"),
           octo.check, octo.token, octo.meters, octo.telemetry, tb.firmware]


def test_junk_answers_are_refused_with_the_readers_own_errors():
    rng = random.Random(306)
    for _ in range(6000):
        raw = {rng.choice(KEYS): junk(rng, 1) for _ in range(rng.randint(0, 6))} if rng.random() < 0.8 else junk(rng)
        for parse in PARSERS:
            try:
                parse(raw)
            except OWN:
                pass


def test_a_number_where_a_list_belongs_is_skipped():
    got = geo.GeoReading()
    geo.live({"power": 5}, got)
    geo.periodic({"totalConsumptionList": 5, "currentCostsElec": "x", "activeTariffList": 1.5}, got)
    assert got.supplies == {}
    acc = {"data": {"account": {"electricityAgreements": 7, "gasAgreements": "x"}}}
    assert octo.meters(acc) == ([], 0)
    assert octo.meters({"data": {"account": {"electricityAgreements": [{"meterPoint": {"meters": 3}}]}}}) == ([], 0)
    assert hw.parse({"active_power_w": 100, "external": 5}).gas_m3 is None
