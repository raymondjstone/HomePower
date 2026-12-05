"""Smart meters in the control loop: reading them, solar they measure from another inverter, their energy totals, their
alerts (offline, reading the wrong way round) and what the panel and reports show of them.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncio
import time as _time

from .core.meters import KINDS as METER_KINDS, SOLAR_FLOOR_W, MeterReading, ext_solar
from .core.models import Actual
from .core.sanity import REVERSED_MIN_W, cannot_export
from .coord_base import _LOGGER, OFFLINE_ALERT_AFTER_S, OTHER_SOLAR

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .core.alerts import AlertTracker
    from .core.energy import EnergyMeter
    from .core.settings import AppSettings
    from .manager import HomePowerManager

# a rise of more than this, and more than half of what the counter said before, is a scale change (a firmware that counts in
# other steps), not use; days of real use after a long restart are a small part of a counter's lifetime total
METER_MAX_RISE_KWH = 50.0
METER_DIP_S = 600.0         # an Anker meter's counter read lower than before: a misread until it has stayed lower this long
METER_HOLD_S = 60          # a smart meter's last reading is kept this long through failed reads


class CoordMetersMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _log: Any
        _log_failure: Any
        _meter_good: dict[str, tuple[MeterReading, float]]
        _notify: Any
        alerts: AlertTracker
        hass: HomeAssistant
        manager: HomePowerManager
        meter: EnergyMeter
        meter_readings: dict[str, MeterReading]
        meters: list[tuple[dict[str, Any], Any]]
        settings: AppSettings
        solar_ext_source: str

    def set_meters(self, meters: list[tuple[dict[str, Any], Any]]) -> None:
        """The smart meters to read (manager.build_meters): readings of a removed meter are forgotten."""
        self.meters = meters
        if hasattr(self, "set_circuits"):           # each circuit channel is a socket (coord_sockets)
            from .core.meters import circuit_sockets
            self.set_circuits(circuit_sockets([m for m, _src in meters]))
        keep = {m["meter_id"] for m, _src in meters}
        self.meter_readings = {k: v for k, v in self.meter_readings.items() if k in keep}
        alerts = getattr(self, "alerts", None)
        if alerts is not None:          # a removed meter's alert goes with it (and its notification is taken down)
            for key in alerts.keys():
                if key.startswith("meteroffline:") and key.split(":", 1)[1] not in keep:
                    for k in alerts.forget(key):
                        self.hass.async_create_task(self._notify(k, "", False))

    async def _read_meters(self) -> None:
        """Read every smart meter, side by side (with the batteries). A meter that fails is a reading that says so."""
        meters = list(self.meters)

        async def one(m: dict[str, Any], src: Any) -> MeterReading:
            try:
                r: MeterReading = await src.read()
                return r
            except Exception as err:  # noqa: BLE001 - one meter can never stop the cycle
                self._log_failure(f"meter {m['meter_id']}", "could not read the meter %s", m["name"])
                return MeterReading(online=False, error=str(err) or type(err).__name__)

        reads = await asyncio.gather(*(one(m, src) for m, src in meters))
        now = _time.monotonic()
        good = self._meter_good
        current = {m["meter_id"] for m, _s in self.meters}
        for (m, _src), r in zip(meters, reads):
            mid = m["meter_id"]
            if mid not in current:
                continue          # removed while it was being read
            if r.online:
                good[mid] = (r, now)
            elif mid in good and now - good[mid][1] <= METER_HOLD_S:
                # one missed read (a busy meter, a dropped connection) is not a meter gone: its last reading stands a little
                # while, so the grid reading does not jump to another source and back
                last, at = good[mid]
                r = MeterReading(online=True, channels=last.channels, grid_w=last.grid_w, solar_w=last.solar_w, house_w=last.house_w, missing=last.missing,
                                 info={**last.info, "age_s": (last.info.get("age_s") or 0.0) + now - at}, error=f"last reading kept: {r.error}")
            self.meter_readings[mid] = r
        for mid in set(good) - current:
            good.pop(mid, None)

    def _ext_solar(self, actuals: dict[str, Actual]) -> float | None:
        """Solar from another inverter (not a battery's own panels): what the smart meters measure, else what the Anker
        batteries say their paired meter measures. Kept out of the batteries' own solar: it never charges a battery directly."""
        bat = [a.pv_ext_w for a in actuals.values() if a.online and a.pv_ext_w is not None]
        if not any(v >= SOLAR_FLOOR_W for v in bat) and OTHER_SOLAR not in self.manager.pv_seen:
            bat = []          # every Anker battery reports 0 there when nothing is paired: that is no solar system, not "0 W of solar"
        w, self.solar_ext_source = ext_solar([(m, self.meter_readings.get(m["meter_id"])) for m, _src in self.meters], bat)
        return w

    async def _check_meters_reversed(self, now_s: float) -> None:
        """A smart meter whose grid reading says the house exports when nothing could make power (the sun down, no battery
        discharging, no solar measured), for half an hour: its grid clamp faces the other way. Tick Reverse fixes it."""
        if not getattr(self, "meters", None) and not any(k.startswith("meterreversed:") for k in self.alerts.keys()):
            return                                         # no meters, nothing raised: nothing to look at
        sun = self.hass.states.get("sun.sun")
        night = sun is not None and sun.state == "below_horizon"
        snap = getattr(self, "_snap", None)
        states = [st.actual for st in snap.devices.values()] if snap is not None else []
        acts = [a for a in states if a is not None and a.online]
        out_w = sum(max(0.0, -(a.power_w or 0.0)) for a in acts)
        solar = sum(max(0.0, a.pv_w or 0.0) for a in acts) + float(getattr(self, "solar_ext_w", None) or 0.0)
        # a battery that cannot be read (offline, or no power figure) may be discharging all the same: nothing can be ruled out
        unseen = any(a is None or not a.online or a.power_w is None for a in states)
        quiet = cannot_export(night, out_w, solar) and not unseen
        found: dict[str, tuple[str, float]] = getattr(self, "grid_found", None) or {}
        cfgs: dict[str, str] = self.__dict__.setdefault("_reversed_cfg", {})     # each raised alert: the meter's settings then
        for m, _src in list(getattr(self, "meters", [])):
            r = getattr(self, "meter_readings", {}).get(m["meter_id"])
            key = f"meterreversed:{m['meter_id']}"
            now_cfg = repr(m.get("channels"))
            if key in self.alerts.active() and cfgs.get(key, now_cfg) != now_cfg:
                # its settings changed since (Reverse ticked, another sensor): judged afresh, from the next night
                for k in self.alerts.forget(key):
                    self._log("meters", f"resolved: smart meter {m['name']}'s settings changed: its direction is checked again")
                    await self._notify(k, "", False)
            readable = r is not None and r.online and r.grid_w is not None and not (r.error or "").startswith("last reading kept")
            if not (quiet and readable):
                # no verdict now (daytime, solar or a battery discharging or unread, or no reading of the meter): a raised alert
                # stands as it is (sunrise does not turn the clamp round); one not raised yet starts its half hour again
                if key not in self.alerts.active():
                    self.alerts.observe(key, False, now_s)
                continue
            # another reading of the house's grid that also says exporting: the house really is exporting (something HomePower
            # does not know of is making power), and this meter reads it the right way round
            # (not the X1 an X1's meter is read through: its grid figure is this same meter, not another reading)
            same = {f"meter.{m['meter_id']}", f"bat.{(m.get('connection') or {}).get('battery')}"}
            agreed = any(w < -REVERSED_MIN_W / 2 for k, (_n, w) in found.items() if k not in same)
            backwards = bool(not agreed and r is not None and r.grid_w is not None and r.grid_w < -REVERSED_MIN_W)
            flip = ("untick Reverse on its grid part: it is ticked"
                    if any(c.get("role") == "grid" and c.get("invert") for c in (m.get("channels") or [])) else "tick Reverse on its grid part")
            msg = (f"Smart meter {m['name']} has said the house is exporting (now {-(r.grid_w or 0):.0f} W, over {REVERSED_MIN_W:.0f} W "
                   "throughout the last 30 minutes) at night, with no battery HomePower reads discharging and no solar. Either its grid "
                   f"clamp faces the other way (edit it on the Meters tab and {flip}), or something HomePower does "
                   "not know of is making power (a battery or inverter not added to HomePower): then snooze or suppress this alert."
                   if backwards and r is not None else f"Smart meter {m['name']} no longer looks as if it reads the wrong way round.")
            ev = self.alerts.observe(key, backwards, now_s, 1800)
            if ev == "raised":
                cfgs[key] = now_cfg
            elif ev:
                cfgs.pop(key, None)
            if ev:
                self._log("meters", ("ALERT: " if ev == "raised" else "resolved: ") + msg)
                await self._notify(key, msg, ev == "raised")
        for key in self.alerts.keys():                     # a meter removed: its alert goes
            if key.startswith("meterreversed:") and key.split(":", 1)[1] not in {m["meter_id"] for m, _s in getattr(self, "meters", [])}:
                cfgs.pop(key, None)
                for k in self.alerts.forget(key):
                    await self._notify(k, "", False)

    async def _check_meter_alerts(self, now_s: float) -> None:
        """A smart meter that has had no reading for as long as a battery would be called offline (Settings, "offline after"):
        filed under Repairs, cleared when it answers again. Its grid reading has gone to the next source meanwhile."""
        after = max(OFFLINE_ALERT_AFTER_S, 60.0 * float(getattr(self.settings, "offline_after_min", 1) or 1))
        # while Home Assistant is still starting, other integrations' sensors (a Shelly meter's) are still being added: no
        # reading then is not a meter gone
        state = getattr(getattr(self, "hass", None), "state", None)            # (CoreState: by its value, as tests run without HA)
        starting = str(getattr(state, "value", state) or "").upper() in ("NOT_RUNNING", "STARTING")
        for m, _src in list(getattr(self, "meters", [])):
            try:
                mid, name = m["meter_id"], m["name"]
                r = getattr(self, "meter_readings", {}).get(mid)
                part = bool(r is not None and r.online and r.missing)     # it reads, but not a part HomePower needs
                # a kWh counter that has not moved yet (a solar counter at night after a restart) is waiting, not broken
                down = r is not None and (not r.online or part) and not r.waiting and not starting
                parts = (("the grid reading", "grid"), ("the solar from another inverter", "solar"), ("the house's use", "house"),
                         ("its circuits' readings", "circuit"))
                what = " and ".join(x for x, role in parts if any(c["role"] == role for c in m["channels"]))
                why = (f"its {' and '.join(r.missing)} part has no reading (check that part's sensors)" if part and r
                       else r.error if r and r.error else "it does not answer")
                if part and r:
                    what = " and ".join(x for x, role in parts if role in r.missing)
                msg = (f"Smart meter {name} has no reading: {why}. "
                       f"HomePower goes without {what or 'its readings'} from it until it answers again"
                       + (" (the grid reading comes from the next source in Settings > Grid meter meanwhile)." if "grid" in what else ".")
                       if down else f"Smart meter {name} is reading again.")
                key = f"meteroffline:{mid}"
                ev = self.alerts.observe(key, down, now_s, after)
                if ev:
                    self._log("meters", ("ALERT: " if ev == "raised" else "resolved: ") + msg)
                    await self._notify(key, msg, ev == "raised")
            except Exception:  # noqa: BLE001 - a meter whose alert cannot be worked out must not stop the others
                self._log_failure(f"alerts meter {m.get('meter_id')}", "could not check the alerts of meter %s", m.get("meter_id"))

    def _meters_for_report(self) -> list[dict[str, Any]]:
        """The smart meters for a bug report: kind, what each channel measures and reads, and how it is going; no names,
        addresses, serials or entity ids."""
        out = []
        for n, (m, _src) in enumerate(self.meters, 1):
            r = self.meter_readings.get(m["meter_id"])
            info = dict(r.info) if r is not None else {}
            for k in ("serial", "channel_age_s"):        # (each channel's age is by its sensor's entity id)
                info.pop(k, None)
            out.append({"meter": f"meter {n}", "kind": m["kind"], "online": bool(r and r.online), "error": r.error if r else None,
                        "grid_w": r.grid_w if r else None, "solar_w": r.solar_w if r else None, "house_w": r.house_w if r else None,
                        "channels": [{"channel": f"channel {i}", "role": c["role"], "reverse": bool(c.get("invert")),
                                      "w": (r.channels.get(c["key"]) if r else None)} for i, c in enumerate(m["channels"], 1)],
                        "info": info})
        return out

    def meters_view(self) -> dict[str, Any]:
        """Each smart meter's last reading, for the panel."""
        from .meter_sources import reading_view

        out: dict[str, Any] = {}
        for m, _src in self.meters:
            try:
                out[m["meter_id"]] = reading_view(m, self.meter_readings.get(m["meter_id"]))
            except Exception:  # noqa: BLE001 - part of the live view, which must always be sent
                _LOGGER.debug("meter view failed", exc_info=True)
                out[m["meter_id"]] = {"online": False, "channels": {}}
        return out

    def _account_meters(self, wall: float) -> None:
        """Each smart meter's own energy totals (its Energy dashboard sensors): its grid, solar and house power added up (its
        circuits' are added up as sockets' are, coord_sockets).
        A meter that has no reading adds nothing (and the next reading starts again, never across the gap)."""
        from .core.meters import meter_energy_keys, meter_house_key

        for m, _src in list(getattr(self, "meters", [])):
            r = getattr(self, "meter_readings", {}).get(m["meter_id"])
            ok = r is not None and r.online and not (r.error or "").startswith("last reading kept")
            gkey, skey = meter_energy_keys(m["meter_id"])
            if (METER_KINDS.get(m.get("kind")) or {}).get("driver") in ("anker_meter", "x1_meter"):
                self._count_meter_grid(m, r.info if ok and r is not None else None, gkey, wall)
            else:
                self.meter.add(gkey, wall, r.grid_w if ok and r is not None else None)
            self.meter.add(skey, wall, r.solar_w if ok and r is not None else None)
            self.meter.add(meter_house_key(m["meter_id"]), wall, r.house_w if ok and r is not None else None)    # None: none

    def _count_meter_grid(self, m: dict[str, Any], info: dict[str, Any] | None, gkey: str, wall: float = 0.0) -> None:
        """An Anker meter's grid energy from its own kWh counters, added as they rise. Only the rise is added (to HomePower's
        own totals, which only ever go up), so ticking Reverse changes where the next energy is counted and never swaps the
        totals already shown (which the Energy dashboard would take as thousands of kWh at once), and a counter that resets
        or changes scale (a firmware update) is a new starting point, not a jump. The last counts are kept with the totals,
        so energy used while Home Assistant was restarting is not lost. A count lower than the last is a misread (a battery
        in trouble reads 0 now and then) until it has stayed lower for METER_DIP_S: taken at once as a reset, every return to
        the real count added the whole count again (an X1's meter, about 30 kWh, piled up over 1300 kWh in two days)."""
        totals = self.meter.totals
        dips: dict[str, tuple[float, float]] = self.__dict__.setdefault("_meter_dips", {})   # (when each counter first read lower, and what)
        for c in m.get("channels", []):
            if c.get("role") != "grid":
                continue
            for end in ("import", "export"):
                last_key = f"mcount:{m['meter_id']}:{c['key']}_{end}"
                now = (info or {}).get(f"{c['key']}_{end}_kwh")
                if not isinstance(now, (int, float)) or now != now or now < 0:
                    continue                                       # no reading: the next one counts from the last
                last = totals.get(last_key)
                if last is not None and now < last:
                    since, low = dips.setdefault(last_key, (wall, float(now)))
                    if wall - since < METER_DIP_S:
                        continue                                   # lower than before: a dip, the last count kept
                    last = low                                     # lower for long: a reset, counted from its first count
                dips.pop(last_key, None)
                totals[last_key] = float(now)
                rise = float(now) - last if last is not None else 0.0
                if last is None or rise <= 0 or (rise > METER_MAX_RISE_KWH and rise > 0.5 * last):
                    continue                                       # the first count, a reset, or a jump (x10 steps): a new start
                into = ("_out" if end == "import" else "_in") if c.get("invert") else ("_in" if end == "import" else "_out")
                totals[gkey + into] = totals.get(gkey + into, 0.0) + rise
