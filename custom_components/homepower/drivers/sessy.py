"""Sessy home battery over the local JSON API of its dongle (#456). Protected by the username and password printed on the
dongle (HTTP basic authentication). No cloud.

  GET  /api/v1/power/status        {"sessy": {"state_of_charge" (0-1), "power" (W, + discharging), "power_setpoint" (W),
                                    "pack_voltage"}, "renewable_energy_phase1..3": {"power"}}   (solar its clamps measure
                                    on the house's own inverters: the battery itself has no panels, #996)
  GET  /api/v1/energy/status       {"sessy_energy": {"import_wh", "export_wh"}}
  GET  /api/v1/ota/status          {"self": {"installed_firmware": {"version"}}}
  GET  /api/v1/power/active_strategy, POST the same with {"strategy": ...}
  POST /api/v1/power/setpoint      {"setpoint": W}: + discharging, - charging (HomePower counts + charging)

Control switches the active strategy to POWER_STRATEGY_API and sends a signed setpoint (about 2.2 kW charging, 1.7 kW
discharging at most). Auto puts back the strategy it was on before HomePower changed it (kept across a restart).

The API is from Sessy's local API documentation and Omnibattery's notes (read for the protocol only, no code taken). Not
verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

import base64

from ..core.models import Actual, Desired, Mode
from .local_http import LocalApiError, LocalHttpDriver, num

API = "POWER_STRATEGY_API"
NOM = "POWER_STRATEGY_NOM"          # Sessy's own "zero on the meter": where it goes back to when HomePower never saw another
MAX_CHARGE_W, MAX_DISCHARGE_W = 2200, 1700


class SessyDriver(LocalHttpDriver):
    NAME = "the Sessy"
    PROBE_HINT = "Is this the Sessy dongle's address, and are the username and password the ones printed on the dongle?"
    QUOTA_NAMES = {
        "state_of_charge": ("State of charge", "%", "live"), "power": ("Battery power (+ discharging)", "W", "live"),
        "power_setpoint": ("Power setpoint", "W", "live"), "pack_voltage": ("Pack voltage", "mV", "live"),
        "solar": ("Renewable energy power", "W", "live"), "strategy": ("Active strategy", "", "live"),
        "import_wh": ("Energy charged", "Wh", "live"), "export_wh": ("Energy discharged", "Wh", "live")}

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._firmware: str | None = None
        self._reads = 0

    def headers(self) -> dict[str, str]:
        login = f"{self.conn.get('username') or ''}:{self.conn.get('password') or ''}".encode()
        return {**super().headers(), "Authorization": "Basic " + base64.b64encode(login).decode()}

    async def _status(self) -> tuple[dict[str, Any], float | None]:
        data = await self.get_json("/api/v1/power/status")
        sessy = data.get("sessy")
        if not isinstance(sessy, dict):
            raise LocalApiError("/api/v1/power/status answered without the battery's status")
        phases = [data.get(f"renewable_energy_phase{i}") for i in (1, 2, 3)]
        solar = [num(p.get("power")) for p in phases if isinstance(p, dict)]
        return sessy, (sum(v for v in solar if v is not None) if solar else None)

    async def _strategy(self) -> str:
        return str((await self.get_json("/api/v1/power/active_strategy")).get("strategy") or "")

    async def _read(self) -> Actual:
        sessy, solar = await self._status()
        strategy = await self._strategy()
        energy: dict[str, Any] = {}
        try:
            got = (await self.get_json("/api/v1/energy/status")).get("sessy_energy")
            energy = got if isinstance(got, dict) else {}
            if self._firmware is None or self._reads % 360 == 0:
                me = (await self.get_json("/api/v1/ota/status")).get("self")
                inst = me.get("installed_firmware") if isinstance(me, dict) else None
                if isinstance(inst, dict):                      # (anything else: the firmware stays unknown)
                    self._firmware = str(inst.get("version") or "") or self._firmware
        except LocalApiError:
            pass                                   # (only its counters and firmware: the readings are what count)
        self._reads += 1
        soc_raw, power, sp = num(sessy.get("state_of_charge")), num(sessy.get("power")), num(sessy.get("power_setpoint"))
        soc = None if soc_raw is None or not 0 <= soc_raw <= 1 else round(soc_raw * 100, 1)
        imp, exp = num(energy.get("import_wh")), num(energy.get("export_wh"))
        self.last_quota = {"state_of_charge": soc, "power": power, "power_setpoint": sp, "pack_voltage": sessy.get("pack_voltage"),
                           "solar": solar, "strategy": strategy, "import_wh": imp, "export_wh": exp}
        if strategy != API:
            mode, set_w = Mode.AUTO, None
        elif sp is None:
            mode, set_w = None, None
        else:
            mode, set_w = (Mode.HOLD, 0) if abs(sp) < 1 else ((Mode.DISCHARGE if sp > 0 else Mode.CHARGE), int(abs(sp)))
        return Actual(online=True, soc=soc, power_w=None if power is None else -power, pv_ext_w=solar, mode=mode, set_power_w=set_w,
                      firmware=self._firmware, own_kwh=(imp / 1000, exp / 1000) if imp is not None and exp is not None else None)

    async def _probe(self) -> dict[str, Any]:
        sessy, solar = await self._status()
        await self._strategy()                      # (its login is checked here too)
        soc_raw, power = num(sessy.get("state_of_charge")), num(sessy.get("power"))
        return {"soc": None if soc_raw is None or not 0 <= soc_raw <= 1 else round(soc_raw * 100, 1), "power_w": None if power is None else -power,
                "pv_w": solar, "model": "Sessy", "max_charge_w": MAX_CHARGE_W, "max_discharge_w": MAX_DISCHARGE_W}

    async def _command(self, desired: Desired) -> None:
        if desired.mode is Mode.AUTO:
            back = str((self.orig or {}).get("strategy") or "")
            if await self._strategy() == API:                # only ever undo the API strategy (HomePower's)
                await self.request("POST", "/api/v1/power/active_strategy",
                                   body={"strategy": back if back and back != API else NOM})
            self.remember(None)
            return
        now = await self._strategy()
        if now not in (API, (self.orig or {}).get("strategy")):
            self.remember({"strategy": now})           # put back on Auto: the last one chosen in its app (#1195)
        w = self.watts(desired, MAX_CHARGE_W if desired.mode is Mode.CHARGE else MAX_DISCHARGE_W)
        if now != API:
            await self.request("POST", "/api/v1/power/active_strategy", body={"strategy": API})
        await self.request("POST", "/api/v1/power/setpoint", body={"setpoint": -w if desired.mode is Mode.CHARGE else w})
