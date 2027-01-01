"""Smart meters in the control loop: reading them, solar they measure from another inverter, their energy totals, their
alerts (offline, reading the wrong way round) and what the panel and reports show of them.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods run on
the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncio
import time as _time

from .core.meters import KINDS as METER_KINDS, SOLAR_FLOOR_W, MeterReading, counted, ext_solar, seen_solar, solar_only
from .core.models import Actual, Mode
from .core.sanity import REVERSED_MIN_W, cannot_export
from .coord_base import _LOGGER, OFFLINE_ALERT_AFTER_S, OTHER_SOLAR, _cancelling
from .drivers.local_http import err_words

if TYPE_CHECKING:
    from .coord_base import Snapshot
    from .core.insights import Diverter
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
CURTAIL_TIMEOUT_S = 10.0   # an inverter's output limit read or set


class CoordMetersMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        _log: Any
        _log_alert: Any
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
        _export_price_now: Any
        _live_grid: Any
        _grid_taken: Any
        grid_shift: float
        diverter: Diverter
        _snap: Snapshot
        _told: Any

    def set_meters(self, meters: list[tuple[dict[str, Any], Any]]) -> None:
        """The smart meters to read (manager.build_meters): readings of a removed meter are forgotten."""
        self.meters = meters
        if hasattr(self, "set_circuits"):           # each circuit channel is a socket (coord_sockets)
            from .core.meters import circuit_sockets
            self.set_circuits(circuit_sockets([m for m, _src in meters]))
        keep = {m["meter_id"] for m, _src in meters}
        self.meter_readings = {k: v for k, v in self.meter_readings.items() if k in keep}
        alerts = getattr(self, "alerts", None)
        if alerts is not None:          # a removed meter's alert goes with it (and its notification is taken down), and so does
            solo = {m["meter_id"] for m, _src in meters if solar_only(m)}      # one under the name it no longer has (#499)
            for key in alerts.keys():
                kind, _, mid = key.partition(":")
                if kind in ("meteroffline", "solaroffline") and (mid not in keep or (kind == "solaroffline") != (mid in solo)):
                    for k in alerts.forget(key):
                        self.hass.async_create_task(self._notify(k, "", False))

    async def _read_meters(self) -> None:
        """Read every smart meter, side by side (with the batteries). A meter that fails is a reading that says so."""
        meters = list(self.meters)

        async def one(m: dict[str, Any], src: Any) -> MeterReading:
            try:
                r: MeterReading = await src.read()
                return r
            except (Exception, asyncio.CancelledError) as err:  # noqa: BLE001 - one meter can never stop the cycle
                if isinstance(err, asyncio.CancelledError) and _cancelling():
                    raise               # this update itself is being stopped: not the meter's failure (#682)
                self._log_failure(f"meter {m['meter_id']}", "could not read the %s %s", "solar inverter" if solar_only(m) else "meter", m["name"])
                return MeterReading(online=False, error=err_words(err))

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
        """Solar from another inverter (not a battery's own panels): what the smart meters measure, else what the
        batteries say their own meter measures (Anker, Sigenergy). Kept out of the batteries' own solar: it never charges a battery directly."""
        makes = {a.config.device_id: str(a.config.extra.get("driver") or "") for a in getattr(self, "adapters", [])}
        bat = seen_solar([(makes.get(did, ""), a.pv_ext_w) for did, a in actuals.items() if a.online and a.pv_ext_w is not None])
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
                self._log_alert("meters", key, ev, msg)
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
                who = "Solar inverter" if solar_only(m) else "Smart meter"        # plug-in solar is an inverter (#499)
                msg = (f"{who} {name} has no reading: {why}. "
                       f"HomePower goes without {what or 'its readings'} from it until it answers again"
                       + (" (the grid reading comes from the next source in Settings > Grid meter meanwhile)." if "grid" in what else ".")
                       if down else f"{who} {name} is reading again.")
                key = f"{'solaroffline' if solar_only(m) else 'meteroffline'}:{mid}"
                via = (m.get("connection") or {}).get("battery")
                snap = getattr(self, "_snap", None)
                st = snap.devices.get(via) if snap is not None and via else None
                if st is not None and st.link != "online":
                    # read through a battery that is not answering itself (an X1's own meter): that battery's alert says it
                    # all; a second one for the meter is the same outage twice (#536)
                    for k in self.alerts.forget(key):
                        await self._notify(k, "", False)
                    continue
                ev = self.alerts.observe(key, down, now_s, after)
                if ev:
                    self._log_alert("meters", key, ev, msg)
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
            if isinstance(info.get("inverters"), list):  # (an OpenDTU's: each by its name, or its serial when it has none, #657)
                info["inverters"] = len(info["inverters"])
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

    def _meter_counts(self) -> dict[str, tuple[dict[str, tuple[float, float]], dict[str, float]]]:
        """What the smart meters' energy counters went up by this cycle: by role, and by channel (each taken once, #848)."""
        out = {}
        for m, _src in self.meters:
            r = self.meter_readings.get(m["meter_id"])
            if r is not None and r.online and r.kwh:
                out[m["meter_id"]], r.kwh = (counted(m, r.kwh), r.kwh), {}
        return out

    def _account_meters(self, wall: float) -> None:
        """Each smart meter's own energy totals (its Energy dashboard sensors): its grid, solar and house power added up (its
        circuits' are added up as sockets' are, coord_sockets).
        One that misses an answer or two is counted across that (#1022); after more than a few minutes the next reading starts
        again."""
        from .core.meters import meter_energy_keys, meter_house_key

        for m, _src in list(getattr(self, "meters", [])):
            r = getattr(self, "meter_readings", {}).get(m["meter_id"])
            ok = r is not None and r.online and not (r.error or "").startswith("last reading kept")
            counts = getattr(self, "_counts", {}).get(m["meter_id"], ({}, {}))[0]

            def add(key: str, role: str, w: float | None, counts: dict[str, tuple[float, float]] = counts) -> None:
                if role in counts:                 # energy counters: what they counted (#848)
                    self.meter.count(key, *counts[role])
                else:
                    self.meter.add(key, wall, w, bridge=True)
            gkey, skey = meter_energy_keys(m["meter_id"])
            if (METER_KINDS.get(m.get("kind")) or {}).get("driver") in ("anker_meter", "x1_meter"):
                self._count_meter_grid(m, r.info if ok and r is not None else None, gkey, wall)
            else:
                add(gkey, "grid", r.grid_w if ok and r is not None else None)
            add(skey, "solar", r.solar_w if ok and r is not None else None)
            add(meter_house_key(m["meter_id"]), "house", r.house_w if ok and r is not None else None)    # None: none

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

    # ------------------------------------------------------------------ limiting plug-in solar output (#498, core/curtail.py)

    def _init_curtail(self, d: dict[str, Any]) -> None:
        from .core import curtail

        raw = d.get("curtail")
        kept: dict[Any, Any] = raw if isinstance(raw, dict) else {}
        self.curtail_held: dict[str, curtail.Held] = {k: h for k, v in kept.items() if isinstance(k, str) and (h := curtail.held_from(v))}
        # the limit before the last one sent, when (None: before a restart), what was held if it was a put-back (#835)
        sent = d.get("curtail_sent")
        self._curtail_sent: dict[str, tuple[float, float | None, curtail.Held | None]] = {
            k: x for k, v in (sent.items() if isinstance(sent, dict) else ()) if isinstance(k, str) and (x := curtail.sent_from(v))}
        # what an inverter may still turn out to show: a limit whose command failed (it may have arrived all the same), or one put
        # back before it had shown (it shows meanwhile): (what was held, when, whether it was put back) (#1146)
        maybe = d.get("curtail_maybe")
        self._curtail_maybe: dict[str, tuple[curtail.Held, float | None, bool]] = {
            k: (h, None, bool(v.get("back"))) for k, v in (maybe.items() if isinstance(maybe, dict) else ())
            if isinstance(k, str) and (h := curtail.held_from(v))}
        self._curtail_at = -1e18
        self._curtail_over = 0
        self._curtail_set = -1e18           # (the clock when a limit was last changed)
        self._curtail_lock = asyncio.Lock()
        self._curtail_why = ""
        self._curtail_code = ""

    def curtail_dump(self) -> dict[str, Any]:
        from .core.curtail import held_dump

        return held_dump(getattr(self, "curtail_held", {}))

    def curtail_sent_dump(self) -> dict[str, Any]:
        from .core.curtail import held_dump

        return {k: {"before": b, "held": held_dump({k: h})[k] if h else None} for k, (b, _at, h) in self._curtail_sent.items()}

    def curtail_maybe_dump(self) -> dict[str, Any]:
        return {k: {"base": h.base, "set_to": h.set_to, "back": back} for k, (h, _at, back) in self._curtail_maybe.items()}

    def _limiters(self) -> dict[str, Any]:
        """The meters whose solar inverter takes an output limit HomePower can set: meter id -> its reader."""
        from .core.meters import measures

        return {m["meter_id"]: src for m, src in self.meters
                if measures(m, "solar") and getattr(src, "can_limit", None) is not None and src.can_limit()}

    def _curtail_grid(self) -> float | None:
        """The grid reading the solar limits go by: with what the batteries have done since it was taken, and none until there
        is one from after the last change of a limit (else a slow meter's one reading would cut the solar twice, #739)."""
        live: float | None = self._live_grid()
        clock = _time.monotonic()
        age, _clock, span = self._grid_taken(clock)
        if live is None or clock - (age or 0.0) - span < self._curtail_set:
            return None
        return live + self.grid_shift

    async def _curtail_solar(self, now: Any, wall: float, rates: Any) -> None:
        async with self._curtail_lock:             # (a limit on its way is noted before anything is put back, #1060)
            await self._curtail_check(now, wall, rates)

    async def _curtail_check(self, now: Any, wall: float, rates: Any) -> None:
        """Every half minute: plug-in solar turned down while exporting does harm, and back up afterwards (core/curtail.py)."""
        from .core import curtail

        held: dict[str, curtail.Held] = getattr(self, "curtail_held", {})
        s = self.settings
        if not s.solar_curtail and not held and not self._curtail_sent and not self._curtail_maybe:
            return
        if wall - self._curtail_at < curtail.EVERY_S:
            return
        self._curtail_at = wall
        srcs = self._limiters()
        if not srcs and not held:
            return
        load = self.hass.states.get(s.divert_entity) if s.divert_entity and self.diverter.starting else None
        if load is not None and load.state != "unavailable":
            return                 # the spare solar is about to go to the surplus load: not cut from under it (#839)
        exp = self._export_price_now(rates, now)          # (its own price: import prices need not be known, #713)
        active = bool(s.solar_curtail and not getattr(self, "paused", False) and not s.dry_run)
        allow = curtail.allowance(active, exp, s.engine.export_limit_w)
        if allow is not None:
            self._curtail_why = curtail.reason(exp, s.engine.export_limit_w)
            self._curtail_code = curtail.reason_code(exp)
        invs: list[curtail.Inverter] = []
        waiting = False
        for mid, src in srcs.items():
            r = self.meter_readings.get(mid)
            if mid not in held and (allow is None and mid not in self._curtail_sent and mid not in self._curtail_maybe or r is not None and r.info.get("asleep")):
                continue                                    # nothing to do with this one: not asked, or asleep for the night
            try:
                lim, lo, hi = await asyncio.wait_for(src.limit_get(), CURTAIL_TIMEOUT_S)
                step = src.limit_step() if hasattr(src, "limit_step") else 0.0
            except Exception as err:  # noqa: BLE001 - one inverter that cannot be read is left alone, never stops control
                self._log_failure(f"curtail {mid}", "could not read the output limit of %s: %s", mid, err)
                continue
            back_late = self._curtail_shows_ours(curtail.Inverter(mid, lim, lo, hi, None, step), wall)
            if self._curtail_late(mid, lim, wall) or back_late:          # it does not show the last limit sent yet (#835)
                if allow is not None or mid not in held:
                    waiting = True
                    continue
                lim = None                                  # no reason to limit it any more: put back without waiting
            invs.append(curtail.Inverter(mid, lim, lo, hi, r.solar_w if r is not None and r.online else None, step))
        if waiting and allow is not None:
            return                                          # nothing is cut or raised by a grid reading it is still to change
        for mid in [m for m in self._curtail_sent if m not in srcs]:
            del self._curtail_sent[mid]
        for mid in [m for m in self._curtail_maybe if m not in srcs]:
            del self._curtail_maybe[mid]
        for mid in [m for m in held if m not in srcs]:
            held.pop(mid)        # (removed, or no longer limited: delete_meter / save_meter put its limit back, or could not)
        actions, new_held, self._curtail_over = curtail.decide(allow, self._curtail_grid(), invs, held, self._curtail_over, self._curtail_batteries())
        names = {m["meter_id"]: m["name"] for m, _src in self.meters}
        for mid, watts in actions:
            try:
                await asyncio.wait_for(srcs[mid].limit_set(watts), CURTAIL_TIMEOUT_S)
            except Exception as err:  # noqa: BLE001 - tried again at the next check
                self._log_failure(f"curtail {mid}", "could not set the output limit of %s: %s", mid, err)
                if mid in new_held:
                    self._curtail_maybe[mid] = (new_held[mid], wall, False)
                if mid in held:
                    new_held[mid] = held[mid]               # still HomePower's: put back at a later check
                else:
                    new_held.pop(mid, None)                 # never set: nothing to put back
                continue
            self._curtail_set = _time.monotonic()
            was = next(i.limit_w for i in invs if i.id == mid)
            self._curtail_maybe.pop(mid, None)              # (a newer one has arrived)
            if was is None and mid in held and mid not in new_held:
                self._curtail_maybe[mid] = (held[mid], wall, True)
            if was is None or abs(was - watts) <= 1:
                self._curtail_sent.pop(mid, None)
            else:
                self._curtail_sent[mid] = (was, wall, None if mid in new_held else held.get(mid))
            what = f"limited to {watts:.0f} W ({self._curtail_why})" if mid in new_held else f"put back to {watts:.0f} W"
            self._log("solar", f"{names.get(mid, mid)} output {what}")
        self.curtail_held = new_held

    def _curtail_batteries(self) -> float:
        """What the batteries on their own control give the house now, hidden from the grid reading (#1055); one that is planned
        something but was not told it runs itself too (#1242)."""
        use = 0.0
        for did, st in self._snap.devices.items():
            act, told = st.actual, self._told(did)
            if act is not None and act.online and not act.protected and (told is None or told.mode is Mode.AUTO):
                use += max(0.0, -(act.power_w or 0.0))
        return use

    def _curtail_shows_ours(self, inv: Any, wall: float) -> bool:
        """A limit of HomePower's own that shows after all (#1146): held again, so it is put back. True while one that was put
        back already is still showing."""
        from .core.curtail import SETTLE_S, is_ours

        if inv.id not in self._curtail_maybe or inv.limit_w is None:
            return False
        h, at, back = self._curtail_maybe[inv.id]
        if at is None:
            at = wall
            self._curtail_maybe[inv.id] = (h, at, back)
        now = self.curtail_held.get(inv.id)
        shows = is_ours(inv, h) and (h.base is None or abs(inv.limit_w - h.base) > 1) and (now is None or not is_ours(inv, now))
        if shows and back and wall - at < SETTLE_S:
            return True
        if shows:
            self.curtail_held[inv.id] = h
        if shows or wall - at >= SETTLE_S:
            del self._curtail_maybe[inv.id]
        return False

    def _curtail_late(self, mid: str, lim: float | None, wall: float) -> bool:
        """The inverter still shows the limit it had before the last one sent: OpenDTU shows a limit once the inverter has
        answered by radio, a cloud's number minutes later. Not the user's own change meanwhile. One put back that never shows
        it is put back again (#835)."""
        from .core.curtail import SETTLE_S

        sent = self._curtail_sent.get(mid)
        if sent is None or lim is None:
            return False
        before, at, put_back = sent
        if at is None:
            at = wall
            self._curtail_sent[mid] = (before, at, put_back)
        h = self.curtail_held.get(mid)                     # (its own limit from before HomePower's: an older view still, #1146)
        if abs(lim - before) <= 1 or h is not None and h.base is not None and abs(lim - h.base) <= 1 and wall - at < SETTLE_S:
            if wall - at < SETTLE_S:
                return True
            if put_back is not None:
                self.curtail_held[mid] = put_back
        elif h is not None and wall - at < SETTLE_S and abs(lim - h.set_to) <= 1:
            return False                       # it shows: kept all the same, an older view can still follow
        del self._curtail_sent[mid]
        return False

    async def release_curtail(self, only: str | None = None) -> None:
        """Every output limit HomePower lowered put back (or one meter's, `only`, before it is removed). A limit that cannot be
        put back stays held (and saved), to be put back next time."""
        async with self._curtail_lock:
            await self._curtail_put_back(only)

    async def _curtail_put_back(self, only: str | None) -> None:
        from .core import curtail

        held: dict[str, curtail.Held] = getattr(self, "curtail_held", {})
        srcs = {m["meter_id"]: src for m, src in self.meters}
        names = {m["meter_id"]: m["name"] for m, _src in self.meters}
        for mid, h in list(held.items()):
            if only is not None and mid != only:
                continue
            src = srcs.get(mid)
            if src is None or getattr(src, "limit_get", None) is None:
                held.pop(mid)
                continue
            try:
                lim, _lo, hi = await asyncio.wait_for(src.limit_get(), CURTAIL_TIMEOUT_S)
                inv = curtail.Inverter(mid, lim, 0.0, hi, None, src.limit_step() if hasattr(src, "limit_step") else 0.0)
                sent = self._curtail_sent.pop(mid, None)
                if curtail.is_ours(inv, h) or sent is not None and lim is not None and abs(lim - sent[0]) <= 1:
                    await asyncio.wait_for(src.limit_set(curtail.back_to(inv, h)), CURTAIL_TIMEOUT_S)
                    self._log("solar", f"{names.get(mid, mid)} output limit put back to {curtail.back_to(inv, h):.0f} W")
                    if lim is None or not curtail.is_ours(inv, h):
                        self._curtail_maybe[mid] = (h, None, True)
                    if lim is not None and abs(lim - curtail.back_to(inv, h)) > 1:
                        self._curtail_sent[mid] = (lim, None, h)       # (a start before it shows waits for it)
                held.pop(mid)
            except Exception:  # noqa: BLE001 - stopping must still finish
                _LOGGER.warning("could not put the output limit of %s back", mid, exc_info=True)

    def curtail_view(self) -> dict[str, Any]:
        """For the panel: each meter whose output HomePower holds lower now, and why ('price' or 'limit', said by the panel)."""
        held = getattr(self, "curtail_held", {})
        lim = self.settings.engine.export_limit_w
        return {mid: {"limit_w": round(h.set_to), "base_w": None if h.base is None else round(h.base), "why": self._curtail_code,
                      "export_limit_w": lim} for mid, h in held.items()}
