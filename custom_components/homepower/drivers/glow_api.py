"""The Hildebrand Glowmarkt API (Bright app accounts): the smart meter's half-hourly DCC data, tariffs, the meter points and
any Glow display (IHD / CAD) on the account. No Home Assistant imports.

Ported from the Hildebrand Glow (DCC) integration (github.com/raymondjstone/ha-hildebrandglow-dcc, glow_api.py), which is
under the MIT licence:

    Copyright (c) 2019 Harley Watson

    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
    documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
    rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
    persons to whom the Software is furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
    Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
    WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
    COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
    OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

The API: docs.glowmarkt.com/GlowmarktAPIDataRetrievalDocumentationIndividualUserForBright.pdf and
api.glowmarkt.com/api-docs/v0-1/resourcesys/.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp

from .local_http import err_words

_LOGGER = logging.getLogger(__name__)
UTC = timezone.utc

APPLICATION_ID = "b0f1b774-a586-4f72-9edd-27ead8aa7a8d"     # the Bright app's, as Hildebrand's documentation gives it
BASE_URL = "https://api.glowmarkt.com/api/v0-1/"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
TOKEN_EXPIRY_MARGIN = timedelta(hours=12)       # a token lasts 7 days: renewed well before, not once requests fail
TOKEN_LIFETIME_FALLBACK = timedelta(days=7)


class GlowError(Exception):
    """Anything the Glow API client could not do."""


class GlowAuthError(GlowError):
    """The email address or password was refused."""


class GlowConnectionError(GlowError):
    """The API could not be reached."""


class GlowTimeoutError(GlowConnectionError):
    """The API did not answer in time."""


class GlowApiError(GlowError):
    """An answer that was not what was asked for. Its HTTP status tells an endpoint this account never has (404, 403...)
    from one that failed only this time."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class VirtualEntity:
    """A home on the account."""
    id: str
    name: str | None


@dataclass
class Resource:
    """One stream of data of a meter: its usage, its cost, its export."""
    id: str
    classifier: str
    name: str
    base_unit: str
    description: str | None = None
    active: bool | None = None


@dataclass
class TariffRates:
    """The tariff now, in pence."""
    rate: float | None
    standing_charge: float | None


@dataclass
class TariffHistoryEntry:
    """One tariff of the meter's history, in pence."""
    name: str | None
    effective_from: datetime | None
    rate: float | None
    standing_charge: float | None


@dataclass
class CurrentReading:
    """One reading, in the unit the API gave."""
    timestamp: datetime
    value: float
    units: str | None


@dataclass
class GlowDevice:
    """A device on the account: a meter, or a Glow display (its gateway)."""
    id: str
    hardware_id: str | None
    description: str | None
    hardware_ids: dict[str, Any] | None = None


@dataclass
class MeterPoint:
    """A meter point (MPAN for electricity, MPRN for gas), whether it is verified and until when HomePower may read it."""
    mpxn: str
    kind: str
    is_verified: bool | None
    valid_until: datetime | None


def _utc_string(when: datetime) -> str:
    """The naive UTC time the API takes."""
    return when.astimezone(UTC).replace(tzinfo=None).isoformat()


def _parse_single_reading(payload: Any) -> CurrentReading | None:
    """{"units": ..., "data": [[ts, value]]} (the current and meterread endpoints)."""
    if not isinstance(payload, dict):
        return None
    data = payload.get("data") or []
    entry = data[0] if isinstance(data, list) and data else None
    # (JSON's NaN and Infinity read as numbers: no reading, never a sensor showing nan)
    if not isinstance(entry, (list, tuple)) or len(entry) < 2 or (value := _as_float(entry[1])) is None or (at := _stamp(entry[0])) is None:
        return None
    return CurrentReading(timestamp=at, value=value,
                          units=payload.get("units") if isinstance(payload.get("units"), str) else None)


def _parse_device(elt: Any) -> GlowDevice | None:
    if not isinstance(elt, dict) or "deviceId" not in elt:
        return None
    ids = elt.get("hardwareIds")
    return GlowDevice(id=str(elt["deviceId"]), hardware_id=elt.get("hardwareId"), description=elt.get("description"),
                      hardware_ids=ids if isinstance(ids, dict) else None)


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _stamp(ts: Any) -> datetime | None:
    """A Unix time from the API as a UTC time; None for anything else (text, true/false, NaN, or out of range: those raise
    OverflowError or OSError, which nothing above would catch)."""
    if not isinstance(ts, (int, float)) or isinstance(ts, bool):
        return None
    try:
        return datetime.fromtimestamp(ts, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    """Tiered tariffs give their rates as text."""
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _parse_tariff(entry: dict[str, Any]) -> TariffRates | None:
    """The rates now from a tariff document: the live API's currentRates, or the documented plan / planDetail."""
    current = entry.get("currentRates")
    if isinstance(current, dict):
        rate, standing = _as_float(current.get("rate")), _as_float(current.get("standingCharge"))
        if rate is not None or standing is not None:
            return TariffRates(rate=rate, standing_charge=standing)
    rate = standing = None
    for plan in entry.get("plan") or []:
        for detail in (plan.get("planDetail") or []) if isinstance(plan, dict) else []:
            if not isinstance(detail, dict):
                continue
            if rate is None and "rate" in detail:
                rate = _as_float(detail["rate"])
            if standing is None and "standing" in detail:
                standing = _as_float(detail["standing"])
    return None if rate is None and standing is None else TariffRates(rate=rate, standing_charge=standing)


def plain(path: str) -> str:
    """A request's path without the account's own ids: error messages end up in logs, and logs in bug reports."""
    return re.sub(r"[0-9A-Fa-f][0-9A-Fa-f-]{11,}", "<id>", path)


class GlowApiClient:
    """The few calls HomePower needs, with the token renewed before it runs out."""

    def __init__(self, session: aiohttp.ClientSession, username: str, password: str) -> None:
        self._session, self._username, self._password = session, username, password
        self._token: str | None = None
        self._token_expiry = datetime.min.replace(tzinfo=UTC)
        self._auth_lock = asyncio.Lock()

    async def authenticate(self) -> None:
        """Log in; GlowAuthError for a refused email address or password."""
        async with self._auth_lock:
            await self._authenticate()

    def _take_token(self, data: Any) -> bool:
        if not isinstance(data, dict) or not data.get("valid") or "token" not in data:
            return False
        self._token = str(data["token"])
        exp = data.get("exp")
        at = _stamp(exp) if isinstance(exp, (int, float)) and exp > 0 else None
        self._token_expiry = at or datetime.now(UTC) + TOKEN_LIFETIME_FALLBACK
        return True

    async def _authenticate(self) -> None:
        try:
            async with self._session.post(f"{BASE_URL}auth", headers={"Content-Type": "application/json", "applicationId": APPLICATION_ID},
                                          json={"username": self._username, "password": self._password}, timeout=REQUEST_TIMEOUT) as resp:
                if resp.status in (401, 403):
                    raise GlowAuthError("the email address or password was refused")
                if resp.status != 200:
                    raise GlowApiError(f"logging in answered {resp.status}", status=resp.status)
                try:
                    data = await resp.json(content_type=None)
                except ValueError as err:
                    raise GlowApiError("logging in did not answer with JSON") from err
        except asyncio.TimeoutError as err:
            raise GlowTimeoutError("no answer when logging in") from err
        except aiohttp.ClientError as err:
            raise GlowConnectionError(f"could not reach Hildebrand: {err_words(err)}") from err
        if not self._take_token(data):
            raise GlowAuthError("the email address or password was refused")

    async def _refresh_token(self) -> bool:
        """Swap the token for a new one (auth/newToken), so the password is not sent every week. False: log in again."""
        if self._token is None or datetime.now(UTC) >= self._token_expiry:
            return False
        try:
            async with self._session.get(f"{BASE_URL}auth/newToken", headers={"Content-Type": "application/json", "applicationId": APPLICATION_ID,
                                                                            "token": self._token}, timeout=REQUEST_TIMEOUT) as resp:
                if resp.status != 200:
                    return False
                data = await resp.json(content_type=None)
        except (asyncio.TimeoutError, aiohttp.ClientError, ValueError):
            return False
        return self._take_token(data)

    async def _ensure_token(self) -> None:
        async with self._auth_lock:
            if (self._token is None or datetime.now(UTC) >= self._token_expiry - TOKEN_EXPIRY_MARGIN) and not await self._refresh_token():
                await self._authenticate()

    async def _send(self, method: str, path: str, params: dict[str, Any] | None = None) -> tuple[int, Any]:
        async with self._session.request(method, f"{BASE_URL}{path}", params=params, timeout=REQUEST_TIMEOUT,
                                         headers={"Content-Type": "application/json", "applicationId": APPLICATION_ID, "token": self._token or ""}) as resp:
            if resp.status != 200:
                return resp.status, None
            try:
                return resp.status, await resp.json(content_type=None)        # (not always labelled as JSON)
            except ValueError as err:
                raise GlowApiError(f"{method} {plain(path)} did not answer with JSON", status=resp.status) from err

    async def _request(self, path: str, params: dict[str, Any] | None = None, method: str = "GET") -> Any:
        """One call, logged in again once if the token was turned down before its time."""
        await self._ensure_token()
        try:
            status, payload = await self._send(method, path, params)
            if status == 401:
                async with self._auth_lock:
                    await self._authenticate()
                status, payload = await self._send(method, path, params)
            if status != 200:
                raise GlowApiError(f"{method} {plain(path)} answered {status}", status=status)
            return payload
        except asyncio.TimeoutError as err:
            raise GlowTimeoutError(f"no answer to {method} {plain(path)}") from err
        except aiohttp.ClientError as err:
            raise GlowConnectionError(f"could not reach Hildebrand: {err_words(err)}") from err

    async def get_virtual_entities(self) -> list[VirtualEntity]:
        payload = await self._request("virtualentity")
        return [VirtualEntity(id=str(e["veId"]), name=e.get("name")) for e in (payload if isinstance(payload, list) else [])
                if isinstance(e, dict) and "veId" in e]

    async def get_resources(self, ve_id: str) -> list[Resource]:
        payload = await self._request(f"virtualentity/{ve_id}/resources")
        items = payload.get("resources") if isinstance(payload, dict) else None
        return [Resource(id=str(e["resourceId"]), classifier=str(e.get("classifier") or ""), name=str(e.get("name") or ""),
                         base_unit=str(e.get("baseUnit") or ""), description=e.get("description"), active=e.get("active"))
                for e in (items if isinstance(items, list) else []) if isinstance(e, dict) and "resourceId" in e]

    async def get_readings(self, resource_id: str, t_from: datetime, t_to: datetime, period: str, func: str = "sum") -> list[tuple[datetime, float]]:
        """(time, value) pairs; no data is left out, not counted as 0 (nulls asked for)."""
        params = {"from": _utc_string(t_from), "to": _utc_string(t_to), "period": period, "offset": "0", "function": func, "nulls": "1"}
        payload = await self._request(f"resource/{resource_id}/readings", params)
        data = payload.get("data") if isinstance(payload, dict) else None
        return [(at, float(e[1])) for e in (data if isinstance(data, list) else [])
                if isinstance(e, (list, tuple)) and len(e) >= 2 and isinstance(e[1], (int, float)) and not isinstance(e[1], bool)
                and _as_float(e[1]) is not None and (at := _stamp(e[0])) is not None]

    async def catchup(self, resource_id: str) -> Any:
        """Ask Hildebrand to fetch the newest readings from the DCC."""
        return await self._request(f"resource/{resource_id}/catchup")

    async def get_tariff(self, resource_id: str) -> TariffRates | None:
        payload = await self._request(f"resource/{resource_id}/tariff")
        data = (payload.get("data") if isinstance(payload, dict) else None) or []
        return _parse_tariff(data[-1]) if isinstance(data, list) and data and isinstance(data[-1], dict) else None    # the last: in force

    async def get_tariff_list(self, resource_id: str) -> list[TariffHistoryEntry]:
        """The tariff history, oldest first (the API gives it in no order). A time-of-use tariff may have no one rate."""
        payload = await self._request(f"resource/{resource_id}/tariff-list")
        out = []
        for entry in ((payload.get("data") if isinstance(payload, dict) else None) or []):
            if not isinstance(entry, dict):
                continue
            rates = _parse_tariff(entry)
            effective, when = entry.get("effectiveDate") or entry.get("from"), None
            if isinstance(effective, str):
                try:
                    when = datetime.fromisoformat(effective).replace(tzinfo=UTC)     # "2018-12-12 00:00:00": UTC
                except ValueError:
                    when = None
            out.append(TariffHistoryEntry(name=entry.get("displayName") or entry.get("name"), effective_from=when,
                                          rate=rates.rate if rates else None, standing_charge=rates.standing_charge if rates else None))
        out.sort(key=lambda e: e.effective_from or datetime.min.replace(tzinfo=UTC))
        return out

    async def get_current(self, resource_id: str) -> CurrentReading | None:
        """With a Glow display: the power now (W). Without one the API repeats the last stored reading (kWh)."""
        return _parse_single_reading(await self._request(f"resource/{resource_id}/current"))

    async def get_meter_read(self, resource_id: str) -> CurrentReading | None:
        """The meter's register (only with a Glow display); its unit varies by meter."""
        return _parse_single_reading(await self._request(f"resource/{resource_id}/meterread"))

    async def _get_timestamp(self, path: str, key: str) -> datetime | None:
        payload = await self._request(path)
        data = payload.get("data") if isinstance(payload, dict) else None
        ts = data.get(key) if isinstance(data, dict) else None
        return _stamp(ts)

    async def get_last_time(self, resource_id: str) -> datetime | None:
        return await self._get_timestamp(f"resource/{resource_id}/last-time", "lastTs")

    async def get_first_time(self, resource_id: str) -> datetime | None:
        return await self._get_timestamp(f"resource/{resource_id}/first-time", "firstTs")

    async def clear_cache(self, resource_id: str) -> Any:
        """Drop Hildebrand's cached data, so the next answer comes from the data itself."""
        return await self._request(f"resource/{resource_id}/cache", method="DELETE")

    async def get_devices(self) -> list[GlowDevice]:
        payload = await self._request("device")
        return [d for e in (payload if isinstance(payload, list) else []) if (d := _parse_device(e)) is not None]

    async def get_device_for_resource(self, resource_id: str) -> GlowDevice | None:
        """The device a resource comes from: for DCC data the meter itself, its number in hardwareId."""
        return _parse_device(await self._request(f"device/resource/{resource_id}"))

    async def get_meter_points(self) -> list[MeterPoint]:
        payload = await self._request("user/verification/status")
        points = payload.get("meterPointVerification") if isinstance(payload, dict) else None
        return [MeterPoint(mpxn=str(e["mpxn"]), kind=str(e.get("mpxnKey") or "mpxn").lower(), is_verified=e.get("isVerified"),
                           valid_until=_parse_iso_datetime(e.get("isValidUntil")))
                for e in (points if isinstance(points, list) else []) if isinstance(e, dict) and e.get("mpxn") is not None]

    async def get_meter_point_inventory(self, mpxn: str) -> list[dict[str, Any]]:
        """The DCC's list of the devices behind a meter point (meter, comms hub...): maker, model, firmware, EUI."""
        payload = await self._request(f"device/meter-point/{mpxn}/inventory")
        if not isinstance(payload, dict) or not payload.get("valid", True):
            return []
        return [e for e in (payload.get("inventory") or []) if isinstance(e, dict)]

    async def get_meter_point_resources(self, mpxn: str) -> list[str]:
        payload = await self._request(f"device/meter-point/{mpxn}/resources")
        items = payload.get("resources") if isinstance(payload, dict) else None
        return [str(e["resourceId"]) for e in (items if isinstance(items, list) else []) if isinstance(e, dict) and "resourceId" in e]

    async def get_device_last_seen(self, device_id: str) -> datetime | None:
        """When a Glow display last sent anything (None for devices that never say: the meters themselves)."""
        payload = await self._request(f"device/{device_id}/status")
        if not isinstance(payload, dict) or not payload.get("found"):
            return None
        ts = payload.get("value")
        return _stamp(ts) if ts else None
