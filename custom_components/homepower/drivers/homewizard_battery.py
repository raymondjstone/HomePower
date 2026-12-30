"""HomeWizard Plug-In Battery over HomeWizard's local API v2 (#451). No cloud.

The batteries are steered as a group through the P1 meter they are linked to; each battery reports its own charge level.
Both are reached over API v2 (HTTPS with a token, see drivers/homewizard_api.py). HomePower pairs with each when Test
connection is pressed within 30 seconds of a press of its button (a P1 meter already paired on the IHD tab is used as it is).
The tokens are kept by HomePower, never in the battery's settings, so they are never sent to the panel.

  P1 meter  GET /api/batteries   {"mode": "zero" | "to_full" | "standby", "power_w" (+ charging), "target_power_w",
                                  "max_consumption_w", "max_production_w", "battery_count"}
            PUT /api/batteries   {"mode": ...}
  Battery   GET /api/measurement {"state_of_charge_pct", "power_w" (+ charging), "cycles", "energy_import_kwh",
                                  "energy_export_kwh"}

There is no power setpoint, only the group's mode: Auto = the mode the group had before HomePower changed it (zero: the
batteries keep the P1 meter at zero themselves; predictive: HomeWizard's own planning, API 2.3), kept over a restart, Hold =
standby, Charge = to_full (they charge at their own rate). to_full ends by itself: with every battery full the group goes back to
zero, or the mode before it, and would run the house: told to charge still, it is kept on standby then (#1210). No Discharge: on zero they discharge to cover the house.

Since API 2.2 a group also has "permissions" (charge_allowed, discharge_allowed). standby empties them, and zero with none
is standby again, so going back to zero sends them too: the ones it had, else both (#759).

The API is from HomeWizard's API v2 documentation (api-documentation.homewizard.com). Not verified on hardware by HomePower:
run Test control first.
"""
from __future__ import annotations
from collections.abc import Callable
from typing import Any

import asyncio
import time

from ..core.homewizard import HwError
from ..core.models import Actual, Desired, DeviceConfig, Mode
from .homewizard_api import HomeWizardClient, HwAuthError, HwPairWaiting, tls_context
from .local_http import num, pct

MODES = {Mode.AUTO: "zero", Mode.HOLD: "standby", Mode.CHARGE: "to_full"}
READ_BACK = {**{v: k for k, v in MODES.items()}, "predictive": Mode.AUTO}
OWN = ("zero", "predictive")                 # the modes a group runs by itself in
BOTH = ["charge_allowed", "discharge_allowed"]
FULL = "It is full."
FULL_PCT = 95.0                              # a group whose to_full has ended is full, unless its battery reads less than this
FULL_S = 3600.0                              # with no charge level to go by, it is told to charge again after this long


class HomeWizardBatteryDriver:
    QUOTA_NAMES = {
        "mode": ("Battery group mode", "", "live"), "power_w": ("Battery group power (+ charging)", "W", "live"),
        "target_power_w": ("Battery group target power", "W", "live"), "battery_count": ("Batteries", "", "info"),
        "max_consumption_w": ("Max consumption", "W", "info"), "max_production_w": ("Max production", "W", "info"),
        "state_of_charge_pct": ("State of charge", "%", "live"), "battery_power_w": ("Battery power (+ charging)", "W", "live"),
        "cycles": ("Cycles", "", "live"), "energy_import_kwh": ("Energy import", "kWh", "live"),
        "energy_export_kwh": ("Energy export", "kWh", "live")}

    def __init__(self, config: DeviceConfig, session: Any, tokens: Callable[[str], str | None] | None = None,
                 on_token: Callable[[str, str], None] | None = None, orig: dict[str, Any] | None = None,
                 on_orig: Callable[[dict[str, Any] | None], None] | None = None) -> None:
        self.config = config
        self._tokens = tokens or (lambda host: None)
        self._on_token = on_token
        self.conn: dict[str, Any] = config.extra["connection"]
        self.session = session
        self.last_quota: dict[str, Any] = {}
        self.last_error: str | None = None
        self._meter: HomeWizardClient | None = None
        self._refused: set[str] = set()
        self._battery: HomeWizardClient | None = None
        self.orig: dict[str, Any] | None = dict(orig) if isinstance(orig, dict) and orig else None
        self._on_orig = on_orig
        self._full_at: float | None = None           # told to charge, and put on standby as it was full, then

    def _is_full(self) -> bool:
        """Its to_full having ended, is that because it is full?"""
        soc = pct(self.last_quota.get("state_of_charge_pct"))
        return soc >= FULL_PCT if soc is not None else self._full_at is None or time.monotonic() - self._full_at < FULL_S

    def remember(self, value: dict[str, Any] | None) -> None:
        """The group's own mode before HomePower changed it (None: handed back), kept across a restart."""
        self.orig = value
        if self._on_orig is not None:
            self._on_orig(value)

    async def close(self) -> None:
        """Nothing to release: Home Assistant's own web session is shared."""

    async def _client(self, host: str, what: str, tls: Any) -> HomeWizardClient:
        """A client with its token: the one HomePower keeps, else one asked for now (the button pressed in the last 30 s)."""
        token = self._tokens(host)
        if token and token in self._refused:
            token = None                       # refused by the device: paired again (the button pressed in the last 30 s)
        if not token:
            try:
                token = await HomeWizardClient(self.session, host, None, tls).pair()
            except HwPairWaiting as err:
                raise HwError(f"press the button on the {what}, then Test connection within 30 seconds (HomePower pairs with "
                              "it then, once)") from err
            if self._on_token is not None:
                self._on_token(host, token)
        return HomeWizardClient(self.session, host, token, tls)

    async def _clients(self) -> tuple[HomeWizardClient, HomeWizardClient | None]:
        if self._meter is None:
            tls = await asyncio.get_running_loop().run_in_executor(None, tls_context)      # (it loads a certificate)
            meter = await self._client(self.conn["host"], "P1 meter", tls)
            battery = await self._client(self.conn["battery_host"], "battery", tls) if self.conn.get("battery_host") else None
            self._meter, self._battery = meter, battery
        return self._meter, self._battery

    async def _snapshot(self) -> dict[str, Any]:
        meter, battery = await self._clients()
        group = await meter._call("GET", "/api/batteries")
        if not isinstance(group, dict) or "mode" not in group:
            raise HwError("the P1 meter has no Plug-In Batteries linked to it (or its firmware is too old for them)")
        q: dict[str, Any] = {k: group.get(k) for k in ("mode", "power_w", "target_power_w", "battery_count",
                                                      "max_consumption_w", "max_production_w")}
        if battery is not None:
            m = await battery.measurement()
            if isinstance(m, dict):
                q.update(state_of_charge_pct=m.get("state_of_charge_pct"), battery_power_w=m.get("power_w"),
                         cycles=m.get("cycles"), energy_import_kwh=m.get("energy_import_kwh"),
                         energy_export_kwh=m.get("energy_export_kwh"))
        return q

    async def read(self) -> Actual:
        try:
            q = await self._snapshot()
        except HwError as err:
            self.last_error = str(err)
            self._forget(err)
            return Actual(online=False)
        self.last_error = None
        self.last_quota = q
        imp, exp = num(q.get("energy_import_kwh")), num(q.get("energy_export_kwh"))
        # its counters are one battery's, the capacity the whole group's: with more than one HomePower counts for itself (#700)
        alone = (num(q.get("battery_count")) or 1) <= 1
        resting = self._full_at is not None and q.get("mode") == "standby" and self._is_full()       # told to charge, and full
        return Actual(online=True, soc=pct(q.get("state_of_charge_pct")), power_w=num(q.get("power_w")), not_charging=FULL if resting else None,
                      mode=Mode.CHARGE if resting else READ_BACK.get(str(q.get("mode"))), own_kwh=(imp, exp) if alone and imp is not None and exp is not None else None)

    def _forget(self, err: Exception) -> None:
        """A token refused: dropped, so the next connection pairs again (and a kept copy is forgotten)."""
        if isinstance(err, HwAuthError):
            for c in (self._meter, self._battery):
                if c is not None and c.host == err.host and c.token:
                    self._refused.add(c.token)
                    if self._on_token is not None:
                        self._on_token(c.host, "")
            self._meter = None

    async def probe(self) -> dict[str, Any]:
        try:
            q = await self._snapshot()
        except HwAuthError as err:
            self._forget(err)
            raise
        mc, md = num(q.get("max_consumption_w")), num(q.get("max_production_w"))
        return {"soc": pct(q.get("state_of_charge_pct")), "power_w": num(q.get("power_w")), "grid_w": None, "pv_w": None,
                "load_w": None, "ac_w": None, "mode": None, "model": "HomeWizard Plug-In Battery", "serial": None,
                "firmware": None, "capacity_wh": 2700 * int(num(q.get("battery_count")) or 1), "max_charge_w": int(mc) if mc else None,
                "max_discharge_w": int(md) if md else None, "min_soc": None, "control": True}

    async def apply(self, desired: Desired) -> None:
        if desired.mode not in MODES:
            raise ValueError(f"cannot {desired.mode.value}")
        meter, _ = await self._clients()
        group = await meter._call("GET", "/api/batteries")
        now = group if isinstance(group, dict) else {}
        body: dict[str, Any] = {"mode": MODES[desired.mode]}
        if desired.mode is Mode.AUTO:
            if now.get("mode") in OWN:
                if self.orig is not None:
                    self.remember(None)
                self._full_at = None
                return                              # running by itself already, as the user set it (or chose since, #1195)
            own = self.orig or {}
            if own.get("mode") in OWN:
                body["mode"] = own["mode"]
            if "permissions" in now and body["mode"] == "zero":
                body["permissions"] = own.get("permissions") or BOTH
        # (kept over a restart: that it was told to charge, so what it falls to when full is not taken for the user's choice)
        ended = bool(self.orig and self.orig.get("charging")) and now.get("mode") != "to_full" and self._is_full()
        if desired.mode is not Mode.AUTO:
            own = self.orig or {}
            if now.get("mode") in OWN and now["mode"] != own.get("mode") and not (ended and now["mode"] == "zero"):
                own = {"mode": now["mode"], "permissions": now.get("permissions")}
            own = {k: v for k, v in own.items() if k != "charging"}
            if own != (self.orig or {}):
                self.remember(own)
        full = desired.mode is Mode.CHARGE and ended
        self._full_at = (self._full_at or time.monotonic()) if full else None
        if full:
            body["mode"] = "standby"
        await meter._call("PUT", "/api/batteries", body)
        if desired.mode is Mode.CHARGE:
            self.remember({**(self.orig or {}), "charging": True})
        if desired.mode is Mode.AUTO and self.orig is not None:
            self.remember(None)
