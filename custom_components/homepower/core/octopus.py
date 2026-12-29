"""Octopus Home Mini (HA-free): what Octopus's Kraken GraphQL API answers about an account's smart meters and the Home
Mini's readings, read into plain values.

The Home Mini sends the electricity meter's readings to Octopus; the API gives them back with smartMeterTelemetry for the
meter's smart device id (from the account's agreements). Asked once a minute for today's half hours: the newest one's
demand is the power now (W), the half hours' consumptionDelta add up to today's usage (Wh), consumption and export are the
import and export registers (Wh). Octopus allows about 100 requests an hour, so never more often than that."""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

POLL_S = 60                 # once a minute (Octopus: about 100 requests an hour), and slower after a failure
BACKOFF_MAX_S = 900
STALE_S = 40 * 60           # a newest half hour older than this: the Home Mini has stopped sending (its power is not "now")
LIVE_S = 300                # a reading got more than this ago is not the power now
TOKEN_SPARE_S = 300         # a new token this long before the old one expires
ACCOUNT_RX = re.compile(r"^A-[0-9A-F]{8}$")
KEY_RX = re.compile(r"^sk_live_[A-Za-z0-9]{16,64}$")
# Kraken's error codes for a refused key or token
AUTH_CODES = ("KT-CT-1139", "KT-CT-1111", "KT-CT-1143", "KT-CT-1134", "KT-CT-1135", "OE-0103")

TOKEN_MUTATION = "mutation($key: String!) { obtainKrakenToken(input: {APIKey: $key}) { token } }"
ACCOUNT_QUERY = """query($n: String!) { account(accountNumber: $n) {
  electricityAgreements(active: true) { meterPoint { mpan meters(includeInactive: false) {
    serialNumber smartImportElectricityMeter { deviceId } } } }
  gasAgreements(active: true) { meterPoint { mprn meters(includeInactive: false) { serialNumber smartGasMeter { deviceId } } } }
} }"""
TELEMETRY_QUERY = """query($d: String!, $s: DateTime!, $e: DateTime!) {
  smartMeterTelemetry(deviceId: $d, grouping: HALF_HOURLY, start: $s, end: $e) { readAt consumption consumptionDelta demand export }
}"""


class OctoError(ValueError):
    pass


class OctoAuthError(OctoError):
    """The API key (or a token got with it) was refused."""


def valid_account(number: str) -> bool:
    return bool(ACCOUNT_RX.fullmatch(number or ""))


def valid_key(key: str) -> bool:
    return bool(KEY_RX.fullmatch(key or ""))


def _list(v: Any) -> list[Any]:
    """A list from the answer, or none: a number or text where a list belongs is an answer to skip, not an error."""
    return v if isinstance(v, list) else []


def _num(v: Any) -> float | None:
    """A figure the API gives (a number, or a decimal as text)."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def jwt_expiry(token: str) -> float | None:
    """A Kraken token's expiry (its JWT's exp, a Unix time), or None if it cannot be read."""
    try:
        part = token.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("exp")
    except (IndexError, ValueError, AttributeError):
        return None
    return _num(exp) if isinstance(exp, (int, float)) and not isinstance(exp, bool) else None      # (NaN: never refreshed)


def check(raw: Any) -> Any:
    """A GraphQL answer's data; its errors raised (OctoAuthError for a refused key or token)."""
    if not isinstance(raw, dict):
        raise OctoError("Octopus's answer is not one")
    errors = raw.get("errors")
    if isinstance(errors, list) and errors:
        first = errors[0] if isinstance(errors[0], dict) else {}
        ext = first.get("extensions")
        code = str(ext.get("errorCode") or "") if isinstance(ext, dict) else ""
        msg = str(first.get("message") or "error")[:200]
        if code in AUTH_CODES:
            raise OctoAuthError(f"Octopus refused the API key ({code})")
        raise OctoError(f"Octopus answered: {msg}" + (f" ({code})" if code else ""))
    data = raw.get("data")
    if not isinstance(data, dict):
        raise OctoError("Octopus's answer has no data")
    return data


def token(raw: Any) -> str:
    got = check(raw).get("obtainKrakenToken")
    t = got.get("token") if isinstance(got, dict) else None
    if not isinstance(t, str) or not t:
        raise OctoError("Octopus gave no token")
    return t


@dataclass
class OctoMeter:
    """An electricity meter with a smart device the Home Mini reads."""
    device_id: str
    mpan: str
    serial: str


def meters(raw: Any) -> tuple[list[OctoMeter], int]:
    """The account's electricity meters with a smart device id, and how many gas meters it has (not read: the Home Mini's
    gas comes only every half hour, and late)."""
    acc = check(raw).get("account")
    if not isinstance(acc, dict):
        raise OctoError("no such account for that API key")
    out: list[OctoMeter] = []
    for ag in _list(acc.get("electricityAgreements")):
        mp = ag.get("meterPoint") if isinstance(ag, dict) else None
        if not isinstance(mp, dict):
            continue
        for m in _list(mp.get("meters")):
            dev = m.get("smartImportElectricityMeter") if isinstance(m, dict) else None
            did = dev.get("deviceId") if isinstance(dev, dict) else None
            if isinstance(did, str) and did and not any(o.device_id == did for o in out):
                out.append(OctoMeter(device_id=did[:64], mpan=str(mp.get("mpan") or "")[:32], serial=str(m.get("serialNumber") or "")[:32]))
    gas = sum(1 for ag in _list(acc.get("gasAgreements")) if isinstance(ag, dict) and isinstance(ag.get("meterPoint"), dict))
    return out, gas


@dataclass
class OctoReading:
    power_w: float | None          # the newest half hour's demand (+ importing)
    today_kwh: float               # today's half hours added up
    import_kwh: float | None       # the import register
    export_kwh: float | None       # the export register
    read_at: datetime | None       # the newest half hour's time


def parse_dt(v: Any) -> datetime | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo is not None else None


def telemetry(raw: Any) -> OctoReading | None:
    """Today's half hours as one reading; None while there are none (no Home Mini, or none sent today yet)."""
    rows = check(raw).get("smartMeterTelemetry")
    if not isinstance(rows, list):
        return None
    # (by its time: a half hour sent twice counts once in today's use, #910)
    good = list({t: r for r in rows if isinstance(r, dict) and (t := parse_dt(r.get("readAt"))) is not None}.items())
    if not good:
        return None
    good.sort(key=lambda x: x[0])
    last_t, last = good[-1]
    today = sum(v for _, r in good if (v := _num(r.get("consumptionDelta"))) is not None) / 1000.0
    imp, exp = _num(last.get("consumption")), _num(last.get("export"))
    return OctoReading(power_w=_num(last.get("demand")), today_kwh=round(today, 3),
                       import_kwh=None if imp is None else imp / 1000.0, export_kwh=None if exp is None else exp / 1000.0, read_at=last_t)
