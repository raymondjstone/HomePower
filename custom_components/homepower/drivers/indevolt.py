"""Indevolt SolidFlex / PowerFlex (1200, 2000, 3000, 3600) over its local HTTP RPC API (#453). No cloud.

Port 8080, plain HTTP (set the local API to HTTP, not HTTP Digest, in the Indevolt app). One request at a time and at least a
second between two (Indevolt asks for that, and recommends five): HomePower reads once per cycle in one request.

  POST /rpc/Indevolt.GetData?config={"t":[points]}   {"<point>": value, ...}
  POST /rpc/Indevolt.SetData?config={"f":16,"t":47015,"v":[action, power W, target SOC]}   {"result": true}
  GET  /rpc/Sys.GetConfig                            {"device": {"type", "sn", "fw", "f_ver"}}

  6000 battery power (W, + discharging; the direction is taken from 6001 where it gives one, as the sign is not settled for
  every model, #981), 6001 its state (1000 static, 1001 charging, 1002 discharging), 6002 SOC (%), 7101 energy mode (1 self-consumption, 4 realtime, 5 schedule),
  2278 total AC power (W, + charging; its bypass port included), 667 bypass port power (W), 1501 solar output power (W),
  9012 battery temperature (degC; a first-generation model has 7605, its first pack's), 6006 / 6007 total charged / discharged, 114 / 115 its hardware max charge / discharge (W),
  1 model code

Control writes only the realtime command 47015 (action 1 charge / 2 discharge, the power, and a target SOC where it stops by
itself; 0,0,0 stops), which is kept in the device's working memory: gone when it restarts, and it cannot be read back, so a
battery that stands still while it should charge or discharge is sent its command again (#1204). Every other writable point is in its flash, so HomePower
never writes one: the battery must be put in Realtime mode in the Indevolt app first, and HomePower does not change the work
mode. In Realtime mode the battery has no energy management of its own: Auto and Hold both stop it (0 W), so to have it
cover the house choose it as the zero-import battery in Settings.

The API is from Indevolt's local API document and Omnibattery's notes (read for the protocol only, no code taken). Not
verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

import json
import time
from urllib.parse import quote

from ..core.models import Actual, Desired, Mode
from ..core.reconcile import UNSAID, other_level
from .local_http import LocalApiError, LocalHttpDriver, num, pct

REALTIME = 47015
MODE_REALTIME = 4
STATIC, CHARGING, DISCHARGING = 1000, 1001, 1002
AGAIN_S = 300.0                 # told to charge or discharge, but standing still: how often it is told again
POINTS = (6000, 6001, 6002, 7101, 2278, 667, 1501, 9012, 7605, 6006, 6007)
STOP = [0, 0, 0]
TOP_W = 10800
MODELS = {"YZ-E2000G2-SE": "SolidFlex/PowerFlex 1200", "YZ-E2000G2": "SolidFlex/PowerFlex 2000",
          "YZ-E3000": "SolidFlex/PowerFlex 3000", "YZ-E3600": "SolidFlex 3600"}


def battery_w(d: dict[str, Any]) -> float | None:
    """The battery power, + charging."""
    w, state = num(d.get("6000")), num(d.get("6001"))
    if w is None:
        return None
    return abs(w) if state == CHARGING else -abs(w) if state == DISCHARGING else -w


def _config(obj: Any) -> str:
    return "config=" + quote(json.dumps(obj, separators=(",", ":")), safe="")


class IndevoltDriver(LocalHttpDriver):
    NAME = "the Indevolt battery"
    PORT = 8080
    MIN_GAP_S = 1.0
    PROBE_HINT = ("Is this the battery's address, and is its local API on and set to HTTP (not HTTP Digest) in the Indevolt "
                  "app? It answers on port 8080.")
    QUOTA_NAMES = {
        "6000": ("Battery power (+ discharging)", "W", "live"), "6001": ("State (1001 charging, 1002 discharging)", "", "live"),
        "6002": ("Battery SOC", "%", "live"),
        "7101": ("Energy mode (4 = realtime)", "", "live"), "2278": ("Total AC power (+ charging)", "W", "live"),
        "667": ("Bypass power", "W", "live"), "1501": ("Solar output power", "W", "live"),
        "9012": ("Battery temperature", "°C", "live"), "7605": ("Pack 1 temperature", "°C", "live"),
        "6006": ("Total charging energy", "kWh", "live"),
        "6007": ("Total discharging energy", "kWh", "live")}

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._sent: Desired | None = None
        self._sent_at = 0.0

    async def _data(self, points: tuple[int, ...]) -> dict[str, Any]:
        data = await self.request("POST", "/rpc/Indevolt.GetData", raw_query=_config({"t": list(points)}))
        if not isinstance(data, dict):
            raise LocalApiError("Indevolt.GetData answered something that is not the battery's API")
        return {str(k): v for k, v in data.items()}

    async def _set(self, values: list[int]) -> None:
        data = await self.request("POST", "/rpc/Indevolt.SetData", raw_query=_config({"f": 16, "t": REALTIME, "v": values}))
        if not isinstance(data, dict) or data.get("result") is not True:
            raise LocalApiError("the battery did not accept the realtime command")

    async def _read(self) -> Actual:
        d = await self._data(POINTS)
        self.last_quota = {k: d.get(k) for k in map(str, POINTS)}
        total, bypass = num(d.get("2278")), num(d.get("667"))
        into, out = num(d.get("6006")), num(d.get("6007"))
        temp = num(d.get("9012"))
        realtime = num(d.get("7101")) == MODE_REALTIME
        sent = self._sent
        if realtime and sent is None and self.orig:
            mode, set_w = Mode.HOLD, 0           # a command left running from before a restart: read as Hold, so it is stopped
        elif not realtime or sent is None:
            mode, set_w = Mode.AUTO, None
        else:
            mode, set_w = sent.mode, (self.watts(sent, TOP_W) if sent.mode in (Mode.CHARGE, Mode.DISCHARGE) else 0)
        return Actual(online=True, soc=pct(d.get("6002")), power_w=battery_w(d),
                      ac_w=None if total is None or bypass is None else -(total - bypass), pv_w=num(d.get("1501")),
                      mode=mode, set_power_w=set_w, temp_c=num(d.get("7605")) if temp is None else temp,
                      own_kwh=(into, out) if into is not None and out is not None else None)

    async def _probe(self) -> dict[str, Any]:
        cfg = await self.get_json("/rpc/Sys.GetConfig")
        got = cfg.get("device")
        dev: dict[str, Any] = got if isinstance(got, dict) else {}
        d = await self._data((6000, 6001, 6002, 7101, 114, 115, 1))
        mc, md = num(d.get("114")), num(d.get("115"))
        code = str(d.get("1") or "").strip()
        return {"soc": pct(d.get("6002")), "power_w": battery_w(d),
                "model": "Indevolt " + MODELS.get(code, code or "SolidFlex / PowerFlex"), "serial": str(dev.get("sn") or "") or None,
                "firmware": str(dev.get("f_ver") or dev.get("fw") or "") or None,
                "max_charge_w": int(mc) if mc else None, "max_discharge_w": int(md) if md else None}

    def _stop_at(self, desired: Desired) -> int:
        """The charge level it stops at by itself."""
        if desired.mode is Mode.CHARGE:
            return int(desired.target_soc or 100)
        return max(5, int(desired.reserve_soc if desired.reserve_soc is not None else self.config.caps.min_soc))

    def behind(self, desired: Desired, soc: float | None = None) -> str | None:
        """Why a command it reads as following must be sent all the same: what it was told before a restart is not known, and goes
        on (#1207), or it stops at another charge level (#1208)."""
        sent = self._sent
        if sent is None:
            return UNSAID
        if sent.mode is not desired.mode or desired.mode is Mode.HOLD:
            return None
        return other_level(self._stop_at(sent), self._stop_at(desired), desired.mode, soc)

    async def renew(self) -> None:
        """Each cycle while HomePower may write: a command the battery has lost (it restarted) is sent again (#1204)."""
        sent, soc = self._sent, num(self.last_quota.get("6002"))
        if (sent is None or num(self.last_quota.get("6001")) != STATIC or not self.watts(sent, TOP_W)
                or time.monotonic() - self._sent_at < AGAIN_S):
            return
        if soc is None or (soc < self._stop_at(sent) if sent.mode is Mode.CHARGE else soc > self._stop_at(sent)):
            try:
                await self._command(sent)
            finally:
                self._sent_at = time.monotonic()

    async def _command(self, desired: Desired) -> None:
        if desired.mode in (Mode.AUTO, Mode.HOLD):
            await self._set(STOP)
            self._sent = None if desired.mode is Mode.AUTO else desired
            self.remember(None if desired.mode is Mode.AUTO else {"sent": desired.mode.value})
            return
        d = await self._data((7101,))
        if num(d.get("7101")) != MODE_REALTIME:
            raise LocalApiError("the battery is not in Realtime mode: choose Realtime in the Indevolt app (HomePower never "
                                "changes the work mode itself, as that is written to the battery's flash)")
        w = self.watts(desired, TOP_W)
        self._sent_at = float("inf")          # (one that fails never has the command before it sent again over it, #491)
        await self._set([1 if desired.mode is Mode.CHARGE else 2, w, self._stop_at(desired)])
        self._sent, self._sent_at = desired, time.monotonic()
        self.remember({"sent": desired.mode.value})          # kept over a restart: the battery goes on with the command
