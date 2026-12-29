"""APsystems EZHI hybrid microinverter over its own local HTTP API (#466). No cloud, no account.

Switch "Local Mode" on in the AP EasyPower app first: the API answers only then, and only then does the EZHI follow a set
point. It has no energy management of its own in Local mode: whatever it is told, it holds.

  GET /getDeviceInfo     deviceId, devVer, batteryCapacity (kWh)
  GET /getOutputData     batSoc, batSoh, batP (W, + charging), ogP (W, its grid-side port, - = giving power out), pvP (W),
                         batTemp, devTemp (degC), batCTE / batDTE (lifetime kWh charged / discharged)
  GET /getPower          {"power": "<W>"}: the set point it holds
  GET /setPower?p=<W>    the set point for its grid-side port, -1200 to 1200 W: + gives power out, - takes it in (charging)

The set point is its grid-side (AC) port, not its battery: with its own panels giving power, Hold (0 W) still lets the solar
charge the battery, and Discharge P W is P W into the house, solar first. /setPower answers SUCCESS in every mode, but the EZHI
only acts on it in Local mode, so each command is checked against /getPower.

The API, its fields and their signs are from APsystems' local API manual and the Omnibattery integration's notes (GPL-3.0,
read for the protocol only, no code taken). Not verified on hardware by HomePower: use Test control before relying on it.
"""
from __future__ import annotations
from typing import Any

import asyncio
import logging

from ..core.models import Actual, Desired, DeviceConfig, Mode
from .local_http import err_words

_LOGGER = logging.getLogger(__name__)

MAX_POWER_W = 1200
TIMEOUT_S = 10.0
SET_TOLERANCE_W = 5          # what it may round a set point by and still have taken it
INFO_EVERY = 360             # the firmware is read again every this many reads (an hour at 10 s)


class EzhiError(Exception):
    """Anything that went wrong talking to the EZHI: shown to the user as it is."""


def _num(v: Any) -> float | None:
    """A number the API gave as a number or a string; None for anything else (or NaN / absurd)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if f == f and abs(f) < 1e7 else None


class EzhiDriver:
    # its /getOutputData values on the battery's sheet, named as APsystems' local API manual describes them
    QUOTA_NAMES: dict[str, tuple[str, str, str]] = {
        "batSoc": ("Battery state of charge", "%", "live"), "batSoh": ("Battery state of health", "%", "live"),
        "batP": ("Battery power (+ charging)", "W", "live"), "ogP": ("On-grid port power (- = output)", "W", "live"),
        "pvP": ("Solar power", "W", "live"), "batTemp": ("Battery temperature", "°C", "live"),
        "devTemp": ("Inverter temperature", "°C", "live"), "batCTE": ("Battery energy charged (lifetime)", "kWh", "live"),
        "batDTE": ("Battery energy discharged (lifetime)", "kWh", "live")}

    def __init__(self, config: DeviceConfig, session: Any) -> None:
        self.config = config
        c = config.extra["connection"]
        host = str(c["host"])
        host = f"[{host}]" if ":" in host and not host.startswith("[") else host          # (an IPv6 address, #716)
        self._base = f"http://{host}:{int(c.get('port') or 80)}"
        self._session = session
        self.last_quota: dict[str, Any] = {}     # the last /getOutputData answer, for the battery's sheet
        self.last_error: str | None = None
        self._mode: Mode | None = None           # what HomePower last set: a 0 W set point is Hold if it was, else Auto
        self._firmware: str | None = None
        self._reads = 0

    async def close(self) -> None:
        """Nothing to release: Home Assistant's own web session is shared."""

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        import aiohttp

        try:
            # (a fresh connection each time: small embedded web servers drop kept-alive connections without saying so)
            async with self._session.get(self._base + path, params=params, headers={"Connection": "close"},
                                         timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
                if resp.status != 200:
                    raise EzhiError(f"{path} answered HTTP {resp.status}")
                body = await resp.json(content_type=None)
        except EzhiError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise EzhiError(f"{path}: {err_words(err)}") from err
        if not isinstance(body, dict):
            raise EzhiError(f"{path} answered something that is not the EZHI's API")
        if body.get("message") not in (None, "SUCCESS"):
            raise EzhiError(f"{path}: the EZHI answered {str(body.get('message'))[:80]!r}")
        data = body.get("data", body)
        if not isinstance(data, dict):
            raise EzhiError(f"{path} answered without its data")
        return data

    async def _setpoint(self) -> int | None:
        """The set point it holds, in its own sign (+ out); None when the answer names none."""
        data = await self._get("/getPower")
        v = _num(data.get("power"))
        if v is None:            # (a firmware that names it differently: its one number)
            nums = [n for x in data.values() if (n := _num(x)) is not None]
            v = nums[0] if len(nums) == 1 else None
        return None if v is None else int(round(v))

    # ------------------------------------------------------------------ read
    async def read(self) -> Actual:
        try:
            out = await self._get("/getOutputData")
            wire = await self._setpoint()
            if self._firmware is None or self._reads % INFO_EVERY == 0:
                try:
                    self._firmware = str((await self._get("/getDeviceInfo")).get("devVer") or "") or self._firmware
                except EzhiError:
                    pass                            # (only its firmware: the readings are what count)
            self._reads += 1
        except EzhiError as err:
            self.last_error = str(err)
            _LOGGER.debug("%s read failed: %s", self.config.device_id, err)
            return Actual(online=False)
        self.last_error = None
        self.last_quota = dict(out)
        soc = _num(out.get("batSoc"))
        og = _num(out.get("ogP"))
        charged, discharged = _num(out.get("batCTE")), _num(out.get("batDTE"))
        mode, set_w = self._mode_from(wire)
        return Actual(online=True, soc=soc if soc is not None and 0 <= soc <= 100 else None, power_w=_num(out.get("batP")),
                      pv_w=_num(out.get("pvP")), ac_w=None if og is None else -og, mode=mode, set_power_w=set_w, set_power_top_w=MAX_POWER_W,
                      temp_c=_num(out.get("batTemp")), soh=_num(out.get("batSoh")), firmware=self._firmware,
                      own_kwh=(charged, discharged) if charged is not None and discharged is not None else None)

    def _mode_from(self, wire: int | None) -> tuple[Mode | None, int | None]:
        if wire is None:
            return None, None                       # not known: never compared, never re-sent for it
        if abs(wire) <= SET_TOLERANCE_W:
            return (Mode.HOLD if self._mode is Mode.HOLD else Mode.AUTO), 0
        return (Mode.DISCHARGE if wire > 0 else Mode.CHARGE), abs(wire)

    async def probe(self) -> dict[str, Any]:
        try:
            info = await self._get("/getDeviceInfo")
            out = await self._get("/getOutputData")
        except EzhiError as err:
            raise EzhiError(f"{err}. Is Local Mode switched on in the AP EasyPower app, and is this the EZHI's address?") from err
        cap = _num(info.get("batteryCapacity"))
        soc, og = _num(out.get("batSoc")), _num(out.get("ogP"))
        return {"soc": soc, "power_w": _num(out.get("batP")), "pv_w": _num(out.get("pvP")), "grid_w": None,
                "load_w": None, "ac_w": None if og is None else -og, "mode": None, "model": "EZHI",
                "serial": str(info.get("deviceId") or "") or None, "firmware": str(info.get("devVer") or "") or None,
                "capacity_wh": int(round(cap * 1000)) if cap and cap > 0 else None,
                "max_charge_w": MAX_POWER_W, "max_discharge_w": MAX_POWER_W, "min_soc": None, "control": True}

    # ------------------------------------------------------------------ write
    async def apply(self, desired: Desired) -> None:
        caps = self.config.caps
        watts = 0                                   # Auto and Hold: 0 W (it has nothing of its own to hand back to)
        if desired.mode in (Mode.CHARGE, Mode.DISCHARGE):
            limit = caps.max_charge_w if desired.mode is Mode.CHARGE else caps.max_discharge_w
            watts = int(max(0, min(desired.power_w if desired.power_w is not None else limit, limit, MAX_POWER_W)))
        wire = -watts if desired.mode is Mode.CHARGE else watts          # its own sign: + gives power out
        await self._get("/setPower", {"p": wire})
        self._mode = desired.mode
        held = await self._setpoint()
        if held is not None and abs(held - wire) > SET_TOLERANCE_W:
            raise EzhiError(f"the EZHI answered SUCCESS but holds {held} W, not {wire} W: switch Local Mode on in the AP "
                            "EasyPower app (it only follows a set point in Local Mode)")
