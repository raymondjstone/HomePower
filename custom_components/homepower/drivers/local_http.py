"""What the vendor drivers that speak a battery's own local HTTP API share (#451, #453, #454, #456): the requests, their
failures in plain words, reading into Actual and the battery's sheet.

A fresh connection for each request: the small web servers in these batteries drop kept-alive connections without saying so.
"""
from __future__ import annotations
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import asyncio
import json
import re
import logging
import time

from ..core.models import Actual, Desired, DeviceConfig, Mode

_LOGGER = logging.getLogger(__name__)

TIMEOUT_S = 10.0


class LocalApiError(Exception):
    """Anything that went wrong talking to the battery: shown to the user as it is."""


def err_words(err: BaseException) -> str:
    """A failed request's error for the user: its own text, else plain words, never only an exception's name ("TimeoutError",
    #550) nor aiohttp's own notes ("0, message='', url='http://...'")."""
    kinds = {c.__name__ for c in type(err).__mro__}
    if "TooManyRedirects" in kinds:
        return "it keeps sending the request somewhere else"
    if kinds & {"ClientPayloadError", "HttpProcessingError"}:
        return "the answer was cut short or damaged"
    if "ClientResponseError" in kinds or isinstance(err, (json.JSONDecodeError, UnicodeDecodeError)):     # (a web page, say)
        # (a refusal by its status is told by the callers, before this)
        return "the answer was not understood: something else may be at that address"
    if str(err):
        return re.sub(r" ssl:(<[^>]*>|\w+)", "", str(err))        # ("... :443 ssl:<ssl.SSLContext object at 0x...> [reason]", #1023)
    return "no answer in time" if isinstance(err, (asyncio.TimeoutError, TimeoutError)) else f"the request failed ({type(err).__name__})"


async def read_capped(resp: Any, most: int, who: str) -> bytes:
    """An answer's body, given up once it is longer than `most` bytes: one that never ends must not fill the computer's memory
    (not all say their length first)."""
    got = bytearray()
    async for part in resp.content.iter_chunked(65536):
        got += part
        if len(got) > most:
            raise OSError(f"{who} sent an answer too long to read")
    return bytes(got)


def num(v: Any) -> float | None:
    """A number the API gave as a number or a string; None for anything else (or NaN / absurd)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if f == f and abs(f) < 1e9 else None


def pct(v: Any) -> float | None:
    f = num(v)
    return f if f is not None and 0 <= f <= 100 else None


class LocalHttpDriver:
    NAME = "the battery"
    PORT = 80
    SCHEME = "http"
    MIN_GAP_S = 0.0                   # the least time between two requests (a battery that asks for it)
    PROBE_HINT = ""
    QUOTA_NAMES: dict[str, tuple[str, str, str]] = {}

    def __init__(self, config: DeviceConfig, session: Any, orig: dict[str, Any] | None = None,
                 on_orig: Callable[[dict[str, Any] | None], None] | None = None) -> None:
        self.config = config
        self.conn: dict[str, Any] = config.extra["connection"]
        host = str(self.conn["host"])
        host = f"[{host}]" if ":" in host and not host.startswith("[") else host
        self.base = f"{self.SCHEME}://{host}:{int(self.conn.get('port') or self.PORT)}"
        self.session = session
        self.last_quota: dict[str, Any] = {}
        self.last_error: str | None = None
        self.orig: dict[str, Any] | None = dict(orig) if isinstance(orig, dict) and orig else None
        self._on_orig = on_orig
        self._last_at = 0.0
        self._top: int | None = None              # the hardware's most, where the battery's limit is set above it (#760)
        self._lock = asyncio.Lock()

    async def close(self) -> None:
        """Nothing to release: Home Assistant's own web session is shared."""

    def remember(self, value: dict[str, Any] | None) -> None:
        """The battery's own setting before HomePower changed it (None: handed back), kept across a restart."""
        self.orig = dict(value) if value else None
        if self._on_orig is not None:
            try:
                self._on_orig(self.orig)
            except Exception:  # noqa: BLE001 - failing to save must never stop a command
                _LOGGER.debug("could not save the battery's own setting", exc_info=True)

    def headers(self) -> dict[str, str]:
        return {"Connection": "close"}

    def ssl(self) -> Any:
        return None

    async def request(self, method: str, path: str, body: Any = None, params: dict[str, Any] | None = None,
                      raw_query: str | None = None) -> Any:
        import aiohttp

        async with self._lock:                    # one request at a time, spaced as the battery asks
            wait = self.MIN_GAP_S - (time.monotonic() - self._last_at)
            if wait > 0:
                await asyncio.sleep(wait)
            url = self.base + path + (f"?{raw_query}" if raw_query else "")
            try:
                kw: dict[str, Any] = {"headers": self.headers(), "timeout": aiohttp.ClientTimeout(total=TIMEOUT_S)}
                if params is not None:
                    kw["params"] = params
                if body is not None:
                    kw["json"] = body
                if (ctx := self.ssl()) is not None:
                    kw["ssl"] = ctx
                async with self.session.request(method, url, **kw) as resp:
                    status = resp.status
                    try:
                        data = await resp.json(content_type=None)
                    except ValueError:
                        data = None
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise LocalApiError(f"{path}: {err_words(err)}") from err
            finally:
                self._last_at = time.monotonic()
        if status in (401, 403):
            raise LocalApiError(f"{self.NAME} refused HomePower's login ({path} answered HTTP {status}): check its credentials")
        if status != 200:
            raise LocalApiError(f"{path} answered HTTP {status}")
        return data

    async def get_json(self, path: str, **kw: Any) -> dict[str, Any]:
        data = await self.request("GET", path, **kw)
        if not isinstance(data, dict):
            raise LocalApiError(f"{path} answered something that is not {self.NAME}'s API")
        return data

    def watts(self, desired: Desired, top: int = 1_000_000) -> int:
        if desired.mode not in (Mode.CHARGE, Mode.DISCHARGE):
            return 0
        caps = self.config.caps
        limit = caps.max_charge_w if desired.mode is Mode.CHARGE else caps.max_discharge_w
        self._top = top if top < limit else None
        return int(max(0, min(desired.power_w if desired.power_w is not None else limit, limit, top)))

    # ------------------------------------------------------------------ to be provided
    async def _read(self) -> Actual:
        raise NotImplementedError

    async def _probe(self) -> dict[str, Any]:
        raise NotImplementedError

    async def _command(self, desired: Desired) -> None:
        raise NotImplementedError

    # ------------------------------------------------------------------ the driver contract
    async def read(self) -> Actual:
        try:
            actual = await self._read()
        except LocalApiError as err:
            self.last_error = str(err)
            _LOGGER.debug("%s read failed: %s", self.config.device_id, err)
            return Actual(online=False)
        self.last_error = None
        return actual if self._top is None else replace(actual, set_power_top_w=self._top)

    async def probe(self) -> dict[str, Any]:
        try:
            info = await self._probe()
        except LocalApiError as err:
            if getattr(err, "answered", False):
                raise                     # it answered, with a reason of its own: the address is right
            raise LocalApiError(f"{err}. {self.PROBE_HINT}".strip()) from err
        base: dict[str, Any] = {"soc": None, "power_w": None, "grid_w": None, "pv_w": None, "load_w": None, "ac_w": None,
                                "mode": None, "model": None, "serial": None, "firmware": None, "capacity_wh": None,
                                "max_charge_w": None, "max_discharge_w": None, "min_soc": None, "control": True}
        return {**base, **info}

    async def apply(self, desired: Desired) -> None:
        if desired.mode not in self.config.caps.supported_modes:
            raise ValueError(f"cannot {desired.mode.value}")
        await self._command(desired)
