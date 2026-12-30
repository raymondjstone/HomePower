"""Zendure SolarFlow over its local HTTP API (#454): SolarFlow 800 / 800 Plus / 800 Pro, 1600 AC+, 2400 AC+ / AC Pro,
3000 Mix AC+, 4000 Mix AC+ / Mix Pro. No cloud, no account.

  GET  /properties/report   {"sn", "product", "properties": {...}, "packData": [{"sn", "socLevel", "state", "power",
                             "maxTemp", "totalVol", "softVersion", "heatState"}, ...]}  (one per battery pack)
  POST /properties/write    {"sn": <serial>, "properties": {...}}

  properties: electricLevel (SOC %), outputPackPower (W into the batteries), packInputPower (W out of them), gridInputPower
  (W taken in on its AC side), outputHomePower (W given out on it), solarInputPower (W), hyperTmp (0.1 K from 273.1 K, as
  Zendure's own integration reads it), acMode (1 charge
  from the grid, 2 give power out), inputLimit / outputLimit (W), chargeMaxLimit / inverseMaxPower (its own limits, W),
  socSet / minSoc (0.1 %)

Charge = acMode 1 with inputLimit, Discharge = acMode 2 with outputLimit, Hold = acMode 2 at 0 W (its own solar still
charges it). smartMode 1 on every command keeps it in the device's working memory instead of its flash (frequent writes would
wear the flash out). Auto puts back the mode and limits it had before HomePower changed them.

The local API is switched on by adding HEMS for the device in the Zendure app and then leaving HEMS again (newer firmware,
under EN 18031, has it off until then). HEMS must be off while HomePower steers it: with HEMS on, the device's own loop
overrides a setpoint within seconds. HomePower notices a setpoint changed back behind its back and says so. A SolarFlow
announces itself on the network (mDNS _zendure._tcp, as Zendure-<model>-<MAC>): HomePower offers one it finds.

Each battery pack (packData): its charge, state (0 standby, 1 charging, 2 discharging; heating while heatState is 1), power,
highest cell temperature (0.1 K from 273.1 K), voltage and software, for the packs table. The battery's temperature is its
coldest pack's (what limits charging in the cold), else the enclosure's (hyperTmp).

The API and its fields are from Zendure's zenSDK documentation and Omnibattery's notes (read for the protocol only, no code
taken). Not verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

from ..core.models import Actual, Desired, Mode, Pack
from .local_http import LocalApiError, LocalHttpDriver, err_words, num, pct

AC_CHARGE, AC_DISCHARGE = 1, 2
DIRECT = 3                      # "pass": the grid feeds its off-grid socket directly
SOCKET_FIRST = ("Something is drawing power from its off-grid socket: with HEMS off, a SolarFlow does not charge from the grid while "
                "that socket is in use (Zendure's design). Unplug it for the hours it charges.")
PACK_STATE = {0: "standby", 1: "charging", 2: "discharging"}


def kelvin10(v: Any) -> float | None:
    """A temperature in 0.1 K from 273.1 K (2731 = 0 °C), as Zendure's own integration reads it, in °C."""
    t = num(v)
    return None if t is None or t <= 0 else round((t - 2731) / 10, 1)


def packs(data: Any) -> tuple[Pack, ...]:
    """The battery packs in a /properties/report's packData, in the order the device lists them."""
    out: list[Pack] = []
    for i, p in enumerate(data if isinstance(data, list) else []):
        if not isinstance(p, dict):
            continue
        state, w = num(p.get("state")), num(p.get("power"))
        if w is not None and state in (1, 2):
            w = abs(w) if state == 1 else -abs(w)          # + charging, as HomePower counts
        vol = num(p.get("totalVol"))
        if vol is not None and vol > 200:
            vol /= 100                                      # some firmware reports it in 0.01 V (4850 = 48.5 V)
        t = kelvin10(p.get("maxTemp"))
        soft = p.get("softVersion")
        out.append(Pack(n=i + 1, serial=str(p.get("sn") or "") or None,
                        software=None if soft in (None, "") else str(soft),
                        status="heating" if num(p.get("heatState")) == 1 else PACK_STATE.get(int(state)) if state is not None else None,
                        voltage_v=round(vol, 2) if vol else None, power_w=w, soc=pct(p.get("socLevel")), temp_max_c=t))
    return tuple(out)


class ZendureDriver(LocalHttpDriver):
    NAME = "the SolarFlow"
    PROBE_HINT = "Is this the SolarFlow's address, and is it on your network (the local API answers on port 80)?"
    QUOTA_NAMES = {
        "electricLevel": ("Battery level", "%", "live"), "outputPackPower": ("Output pack power", "W", "live"),
        "packInputPower": ("Pack input power", "W", "live"), "gridInputPower": ("Grid input power", "W", "live"),
        "outputHomePower": ("Output home power", "W", "live"), "solarInputPower": ("Solar input power", "W", "live"),
        "acMode": ("AC mode", "", "live"), "inputLimit": ("Input limit", "W", "live"), "outputLimit": ("Output limit", "W", "live"),
        "chargeMaxLimit": ("Charge max limit", "W", "info"), "inverseMaxPower": ("Inverse max power", "W", "info"),
        "socSet": ("Target SOC (0.1 %)", "", "live"), "minSoc": ("Minimum SOC (0.1 %)", "", "live"),
        "hyperTmp": ("Hyper temperature (0.1 K)", "", "live")}

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._sn: str | None = None
        self._sent: dict[str, int] | None = None
        self._hub = False                 # paired with a PowerHub, which puts every local setpoint back (#1205)
        self._overridden = False          # a setpoint HomePower sent was changed back (HEMS on)

    async def _report(self) -> dict[str, Any]:
        data = await self.get_json("/properties/report")
        props = data.get("properties")
        if not isinstance(props, dict):
            raise LocalApiError("/properties/report answered without its properties")
        self._sn = str(data.get("sn") or "") or self._sn
        return data

    async def _read(self) -> Actual:
        data = await self._report()
        p: dict[str, Any] = data["properties"]
        self.last_quota = {k: v for k, v in p.items() if isinstance(v, (int, float, str)) and not isinstance(v, bool)}
        self._hub = bool(num(p.get("powerhubStatus")))
        if self._sent:
            # its own loop (HEMS) took over: the AC mode changed back, or a limit HomePower set was put to 0 (a limit merely
            # trimmed to the device's own maximum is not that)
            self._overridden = any(
                num(p.get(k)) is not None and (num(p.get(k)) != v if k == "acMode" else (v > 0 and num(p.get(k)) == 0))
                for k, v in self._sent.items())
        into, out = num(p.get("outputPackPower")), num(p.get("packInputPower"))
        ac_in, ac_out = num(p.get("gridInputPower")), num(p.get("outputHomePower"))
        found = packs(data.get("packData"))
        cold = [x.temp_max_c for x in found if x.temp_max_c is not None]
        temp = min(cold) if cold else kelvin10(p.get("hyperTmp"))
        mode_raw, lim_in, lim_out = num(p.get("acMode")), num(p.get("inputLimit")), num(p.get("outputLimit"))
        mode: Mode | None = None
        set_w: int | None = None
        if mode_raw == AC_CHARGE:          # (at 0 W too: else a charge sent at 0 W reads as no mode and is sent again each cycle)
            mode, set_w = Mode.CHARGE, int(lim_in or 0)
        elif mode_raw == AC_DISCHARGE:
            mode, set_w = (Mode.DISCHARGE, int(lim_out)) if lim_out else (Mode.HOLD, 0)
        if self._sent is None and self.orig is None and mode is not None:
            mode, set_w = Mode.AUTO, None     # not set by HomePower: the device's own setting
        # (its settings saved but nothing sent since: left over from before a restart, read as it is so it is handed back)
        own = num(p.get("chargeMaxLimit" if mode is Mode.CHARGE else "inverseMaxPower"))        # it trims a limit to its own most
        socket = num(p.get("gridOffPower"))        # not in its grid side's figures; below 0: a solar inverter on that socket (#1206)
        held_up = mode is Mode.CHARGE and bool(set_w) and not into and num(p.get("pass")) == DIRECT and (socket or 0) > 0
        return Actual(online=True, not_charging=SOCKET_FIRST if held_up else None, eps_w=None if socket is None else max(0.0, socket),
                      ac_port_apart=socket is not None, set_power_top_w=int(own) if own else None, soc=pct(p.get("electricLevel")),
                      power_w=None if into is None or out is None else into - out,
                      ac_w=None if ac_in is None or ac_out is None else ac_out - ac_in, pv_w=num(p.get("solarInputPower")),
                      mode=mode, set_power_w=set_w, temp_c=temp, packs=found)

    async def _probe(self) -> dict[str, Any]:
        data = await self._report()
        p = data["properties"]
        # no pack, and no charge level either (a pack asleep, or a moment's 0 count, still has its level): plug-in solar
        if num(p.get("packNum")) == 0 and not packs(data.get("packData")) and not num(p.get("electricLevel")):
            err = LocalApiError("this SolarFlow has no battery pack: add it as plug-in solar instead (Inverters > Solar only > "
                                "Add plug-in solar, Zendure SolarFlow with no battery pack)")
            err.answered = True           # type: ignore[attr-defined]
            raise err
        mc, md = num(p.get("chargeMaxLimit")), num(p.get("inverseMaxPower"))
        into, out = num(p.get("outputPackPower")), num(p.get("packInputPower"))
        return {"soc": pct(p.get("electricLevel")), "power_w": None if into is None or out is None else into - out,
                "pv_w": num(p.get("solarInputPower")), "model": f"Zendure {data.get('product') or 'SolarFlow'}",
                "serial": self._sn, "max_charge_w": int(mc) if mc else None, "max_discharge_w": int(md) if md else None,
                "min_soc": int(num(p.get("minSoc")) or 0) // 10 or None}

    async def _write(self, props: dict[str, int]) -> None:
        if not self._sn:
            await self._report()
        await self.request("POST", "/properties/write", body={"sn": self._sn, "properties": props})

    async def _command(self, desired: Desired) -> None:
        if desired.mode is Mode.AUTO:
            if self.orig:                  # (an AC mode it did not report is not written back as 0, which it does not take)
                put = {k: int(v) for k, v in self.orig.items() if k != "acMode" or int(v) in (AC_CHARGE, AC_DISCHARGE)}
                await self._write({**put, "smartMode": 0})
            self._sent, self._overridden = None, False
            self.remember(None)
            return
        warn = self._overridden
        if self.orig is None:
            p = (await self._report())["properties"]
            self.remember({k: int(num(p.get(k)) or 0) for k in ("acMode", "inputLimit", "outputLimit")})
        w = self.watts(desired)
        sent = {"acMode": AC_CHARGE, "inputLimit": w} if desired.mode is Mode.CHARGE else {"acMode": AC_DISCHARGE, "outputLimit": w}
        await self._write({**sent, "smartMode": 1})
        self._sent = sent
        if warn and self._hub:
            raise LocalApiError("the SolarFlow changed HomePower's setpoint back by itself: it is paired with a PowerHub, which takes "
                                "over all control of it. HomePower can only watch it then (switch off 'Let HomePower send commands')")
        if warn:
            raise LocalApiError("the SolarFlow changed HomePower's setpoint back by itself: switch HEMS off in the Zendure app "
                                "(with HEMS on, its own loop overrides any setpoint within seconds)")


# ---------------------------------------------------------------- a SolarFlow as plug-in solar alone (#502)
class ZendureSolarError(Exception):
    """Anything that went wrong reading the SolarFlow as a solar inverter: shown to the user as it is."""


class ZendureSolarClient:
    """A SolarFlow 800 / 800 Pro used as the inverter of a plug-in solar kit with no battery pack (packs may be added later):
    read as a solar inverter (core/meters.py), over the same local API. Its output is what it gives the house
    (outputHomePower), else its panels' input (solarInputPower). With a battery pack it is a battery: refused here, as its
    output would count the battery's power as solar. Its output limit (outputLimit) is written with smartMode 1, to its
    working memory only."""

    TIMEOUT_S = 10.0

    def __init__(self, session: Any, host: str, port: int = 80) -> None:
        if ":" in host and not host.startswith("["):
            host = "[" + host.replace("%", "%25") + "]"
        self.base = f"http://{host}:{int(port or 80)}"
        self.session = session
        self.sn: str | None = None

    async def _ask(self, method: str, path: str, body: Any = None) -> Any:
        import asyncio

        import aiohttp

        try:
            async with self.session.request(method, self.base + path, json=body, headers={"Connection": "close"},
                                            timeout=aiohttp.ClientTimeout(total=self.TIMEOUT_S)) as resp:
                if resp.status != 200:
                    raise ZendureSolarError(f"{path} answered HTTP {resp.status}")
                return await resp.json(content_type=None)
        except ZendureSolarError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise ZendureSolarError(f"{path}: {err_words(err)}. Is its local API switched on (add HEMS in "
                                    "the Zendure app, then leave HEMS again)?") from err

    async def report(self) -> dict[str, Any]:
        data = await self._ask("GET", "/properties/report")
        if not isinstance(data, dict) or not isinstance(data.get("properties"), dict):
            raise ZendureSolarError("/properties/report answered without its properties: is this a Zendure SolarFlow?")
        self.sn = str(data.get("sn") or "") or self.sn
        return data

    async def output(self) -> tuple[float | None, dict[str, Any]]:
        data = await self.report()
        p = data["properties"]
        if (num(p.get("packNum")) or 0) > 0 or packs(data.get("packData")):
            raise ZendureSolarError("this SolarFlow has a battery pack: add it under Inverters > With a battery instead (as "
                                    "solar only, its output would count the battery's power as solar)")
        home, pv = num(p.get("outputHomePower")), num(p.get("solarInputPower"))
        info: dict[str, Any] = {"model": f"Zendure {data.get('product') or 'SolarFlow'}", "serial": self.sn, "panels_w": pv}
        return (home if home is not None else pv), info

    async def limit(self) -> tuple[float | None, float, float]:
        """Its output limit now, and the range it takes (W)."""
        p = (await self.report())["properties"]
        top = num(p.get("inverseMaxPower"))
        return num(p.get("outputLimit")), 0.0, float(top) if top and top > 0 else 800.0

    async def set_limit(self, watts: int) -> None:
        if not self.sn:
            await self.report()
        await self._ask("POST", "/properties/write", {"sn": self.sn, "properties": {"outputLimit": int(watts), "smartMode": 1}})
