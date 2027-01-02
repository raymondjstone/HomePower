"""Telling the user: alerts (filed under Repairs while they last), notifications, heads-ups, the daily summary and weekly digest.

Part of HomePowerCoordinator (coordinator.py), kept in its own file so each file has one concern: the methods
run on the coordinator itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncio
import time as _time
from datetime import datetime, time, timedelta

from homeassistant.util import dt as dt_util

from .adapters.base import DeviceAdapter
from .const import DOMAIN
from .core.clock import message_due
from .core.meter import _ENERGY_KWH, unit_key
from .core.meters import meter_label, solar_only
from .core.models import Actual, Mode, backup_port_w
from .core.anker_x1_map import X1_ALARMS
from .core.alarm_help import FAULT, with_help
from .core.rates import RateTable
from .core.sanity import CHARGING_W, grid_sign_mismatch, judge_grid_sources, mirror_images, offline_hint, readings_disagree, reverse_fix
from .core.reconcile import Decision
from .core.serde import ValidationError
from .coord_base import (_LOGGER, OFFLINE_ALERT_AFTER_S, PROTECT_ALERT_AFTER_S, UNCONFIRMED_ALERT_AFTER, ACTION_PAUSE, ACTION_HAND_BACK, ACTION_SNOOZE, ACTION_BACKUP, ACTION_HOLD, REPAIR_KINDS, clear_repairs, repair_id)
from .drivers.local_http import err_words

SILENT_LINE_S = 86400.0     # a silenced alert is written in the event log once a day at most
PHONE_TIMEOUT_S = 10.0      # a phone notify service that hangs must not hold up the alerts

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from homeassistant.core import Event, HomeAssistant

    from .coord_base import Snapshot
    from .core.alerts import AlertTracker
    from .core.capacity import CapacityLog
    from .core.energy import Ledger
    from .core.insights import DailyStats
    from .core.insights import GridEvents
    from .core.insights import Health
    from .core.insights import HealthTrend
    from .core.insights import UsageHistory
    from .core.pv_health import PvHealth
    from .core.sanity import ChargeWatch, HoldWatch
    from .core.settings import AppSettings
    from .manager import HomePowerManager

# alerts of what a battery itself reports: only a reading of it can raise or end one (a power cut often takes the network with it)
REPORTED_KINDS = frozenset({"grid", "protect", "alarm", "gridsign", "capacity"})


class AlertsMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        calibration: Any
        own_counters: Any
        _phone: Any
        _phone_taken_down: Any
        carbon_month_kg: Any
        month_archive: Any
        glow_local: Any
        set_override: Any
        _fetch_json: Any
        async_request_refresh: Any
        _alert_msgs: dict[str, str]
        _grid_names: dict[str, str]
        _meters_not_whole_house: Any
        _check_meter_alerts: Any
        _check_meters_reversed: Any
        _combined: Any
        _cover_text: Any
        _event_state: dict[str, Any]
        _grid_charging: Any
        _log: Any
        _log_failure: Any
        _snap: Snapshot
        adapters: list[DeviceAdapter]
        meters: list[tuple[dict[str, Any], Any]]
        meter_readings: dict[str, Any]
        alerts: AlertTracker
        last_result: Any
        _sends: Any
        charge_watch: ChargeWatch
        hold_watch: HoldWatch
        daily: DailyStats
        grid_events: GridEvents
        hass: HomeAssistant
        health: Health
        last_grid: float | None
        grid_source: str
        grid_source_key: str
        grid_age_s: float | None
        _house_batteries: Any
        ledger: Ledger
        manager: HomePowerManager
        paused: Any
        pv_health: PvHealth
        release_all: Any
        settings: AppSettings
        shown_actuals: Any
        tariff_comparison: Any
        testing: set[str]
        _measures_house: Any
        trend: HealthTrend
        capacity: CapacityLog
        usage: UsageHistory

    def _offline_hint(self, a: DeviceAdapter) -> str | None:
        """Why this battery may not answer (core/sanity.offline_hint), with any other integration set up at its address."""
        from .core.sanity import shared_address
        host, serial = "", False
        try:
            conn = (self.manager.devices.get(a.config.device_id) or {}).get("connection") or {}
            host, serial = str(conn.get("host") or ""), bool(conn.get("serial"))
            entries = [(str(ce.title or ce.domain), dict(ce.data)) for ce in self.hass.config_entries.async_entries()
                       # (a disabled or ignored entry does not connect: it cannot be knocking the battery off, #538)
                       if ce.domain != DOMAIN and not getattr(ce, "disabled_by", None) and getattr(ce, "source", "") != "ignore"]
            shared = shared_address(entries, host)
        except Exception:  # noqa: BLE001 - a hint only
            shared = []
        return offline_hint(a.config.kind, shared, host, serial)

    def _weekly_digest(self, now: datetime) -> str:
        """One message a week: savings, grid use, outages and how the batteries are doing."""
        cur = self.settings.currency
        days = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 8)]
        from .core.monthly import saved_text

        parts = [f"Last 7 days: the batteries {saved_text(sum(self.ledger.saved(d) for d in days), cur)}."]
        imp = sum(sum(self.usage.days[d]["imp"]) for d in days if d in self.usage.days)
        exp = sum(sum(self.usage.days[d]["exp"]) for d in days if d in self.usage.days)
        if imp or exp:
            parts.append(f"Imported {imp:.0f} kWh from the grid and exported {exp:.0f} kWh.")
        cutoff = (now - timedelta(days=7)).isoformat()
        count, mins = self.grid_events.outages_since(cutoff, now)
        if count:
            parts.append(f"{count} grid outage{'s' if count != 1 else ''}, {mins:.0f} min in total.")
        last_week = (now - timedelta(days=7)).strftime("%G-W%V")
        for a in self.adapters:
            eff = self.health.efficiency(a.config.device_id)
            if eff and eff[-1][0] == last_week:      # the week just ended only: an older figure would be repeated every week
                parts.append(f"{a.config.name}: round-trip efficiency {eff[-1][1]:g}% last week.")
            if (w := self.trend.warning(a.config.device_id, now.strftime("%Y-%m-%d"))):
                parts.append(f"{a.config.name}: {w}.")
        try:
            flag = self.tariff_comparison(30)["monthly"]["cheaper_than_current"]
        except ValueError:
            flag = None
        if flag:
            parts.append(f"{flag['tariff']} has been cheaper than {flag['current']} for {flag['months']} months running.")
        return " ".join(parts)

    def monthly_reports(self, now: datetime, n: int = 12) -> list[dict[str, Any]]:
        """The last `n` months that have records, newest first (core/monthly.py)."""
        from .core.monthly import month_report

        cap = sum(a.config.caps.capacity_wh for a in self.adapters)
        over = now.strftime("%Y-%m")        # (a month after this one: written while the clock was wrong, #1225)
        months = sorted({m for k in (*self.ledger.days, *self.daily.days) if (m := k[:7]) <= over}, reverse=True)[:n]
        # every live update asks: a month that is over is worked out once a day
        about = (now.strftime("%Y-%m-%d"), cap, self.settings.currency, len(self.ledger.days), len(self.daily.days))
        kept: dict[str, Any] = self.__dict__.setdefault("_months_was", {})
        if kept.get("about") != about:
            kept.clear()
            kept["about"] = about
        out = []
        for m in months:
            was = self.month_archive.months.get(m)
            if m < over and m in kept and kept[m][0] is was:
                r = kept[m][1]
            else:
                r = month_report(m, self.ledger.days, self.daily.days, cap, self.settings.currency, was)
                kept[m] = (was, r)
            if r:
                out.append(dict(r))
        for r in out:                       # the CO2 the batteries and solar avoided, with that report on (#364)
            if (kg := self.carbon_month_kg(r["month"])) is not None:
                r["co2_kg"] = kg
        return out

    def _monthly_text(self, now: datetime) -> str:
        from .core.monthly import month_name, month_report, previous_month

        cap = sum(a.config.caps.capacity_wh for a in self.adapters)
        month = previous_month(now.strftime("%Y-%m-%d"))
        r = month_report(month, self.ledger.days, self.daily.days, cap, self.settings.currency)
        kg = self.carbon_month_kg(month)
        co2 = (f" The batteries and solar avoided about {kg:g} kg of CO2." if kg and kg > 0 else
               f" Charging from the grid added about {-kg:g} kg of CO2 more than the batteries and solar avoided." if kg else "")
        return (r["text"] + co2) if r else f"Nothing was recorded in {month_name(month)}."     # (not "2026-11")

    def _repair(self, key: str, message: str, raised: bool) -> bool:
        """A lasting problem goes to Settings > Repairs instead of a notification: it clears itself when the problem ends.
        Returns False when this key is not such a problem, or Repairs is not available (the caller notifies instead)."""
        kind = key.split(":", 1)[0]
        if kind not in REPAIR_KINDS:
            return False
        try:
            from homeassistant.helpers import issue_registry as ir

            iid = repair_id(key)
            if raised:
                # some have an obvious remedy, offered right there (repairs.py): test the battery or stop commanding it; use the
                # cheap hours found in the price history
                fix = {"unconfirmed": "battery", "stuck": "battery", "nothold": "battery", "tariffdrift": "tariff"}.get(kind)
                data: dict[str, Any] = {"fix": fix, "message": message[:500], "title": REPAIR_KINDS[kind]}
                if fix == "battery":
                    data["device_id"] = key.split(":", 1)[1]
                ir.async_create_issue(self.hass, DOMAIN, iid, is_fixable=fix is not None, is_persistent=False, data=data if fix else None,
                                      severity=ir.IssueSeverity.ERROR if kind in ("offline", "unusable", "error", "stuck", "nothold", "grid") else ir.IssueSeverity.WARNING,
                                      translation_key=f"alert_fix_{fix}" if fix else "alert",
                                      translation_placeholders={"title": REPAIR_KINDS[kind], "message": message})
            else:
                ir.async_delete_issue(self.hass, DOMAIN, iid)
            return True
        except Exception:  # noqa: BLE001 - Repairs unavailable: fall back to a notification
            _LOGGER.debug("could not file a repair for %s", key, exc_info=True)
            return False

    def _clear_stale_repairs(self) -> None:
        """At start: Repairs left by the last run are dropped. Any problem that is still there is raised again within minutes."""
        clear_repairs(self.hass)

    def _log_alert(self, who: str, key: str, ev: str, msg: str) -> None:
        """An alert's line in the event log. A silenced one that comes and goes would push everything else out of it (seen
        live: 22 of the last 25 lines), so it is written once a day at most, with only the start of its message (#775)."""
        shown: dict[str, tuple[float, bool]] = self.__dict__.setdefault("_silent_lines", {})     # (when last written, still open)
        if key in getattr(self.manager, "suppressed", {}):
            now, last = _time.monotonic(), shown.get(key)
            if ev == "raised":
                if last is not None and now - last[0] < SILENT_LINE_S:
                    return
                shown[key] = (now, True)
            elif last is None or not last[1]:
                return                       # its start was not written, so neither is its end
            else:
                shown[key] = (last[0], False)
            msg = msg.split(". ")[0]
        else:
            shown.pop(key, None)
        self._log(who, self._alert_line(key, ev, msg))

    def _alert_line(self, key: str, ev: str, msg: str) -> str:
        """An alert's line in the event log: raised or resolved, and said to be silenced when the user silenced it (#635: it
        comes back after every restart, with nothing sent, and must not read as new)."""
        if ev != "raised":
            return "resolved: " + msg
        return "ALERT" + (" (silenced)" if key in getattr(self.manager, "suppressed", {}) else "") + ": " + msg

    async def _notify(self, key: str, message: str, raised: bool) -> None:
        """Tell the user: a notification in Home Assistant and, if chosen, one on the phone. Each is tried on its own, so a
        failure of one never stops the other (and alerts never break the control loop)."""
        nid = f"homepower_alert_{key}"
        if raised and not key.startswith("event_"):      # (a heads-up is never shown again, and each weather warning has a key of its own, #1367)
            self._alert_msgs[key] = message
        silenced = key in getattr(self.manager, "suppressed", {})
        if raised and silenced:
            raised, message = False, ""            # silenced by the user: nothing on screen or phone (taken down if it was)
        repair = self._repair(key, message, raised)
        try:
            if raised and not repair:
                await self.hass.services.async_call("persistent_notification", "create",
                                                    {"title": "HomePower", "message": message, "notification_id": nid})
            else:      # a problem shown under Repairs also clears a notification an older version left for it
                await self.hass.services.async_call("persistent_notification", "dismiss", {"notification_id": nid})
        except Exception:  # noqa: BLE001
            _LOGGER.debug("in-app alert delivery failed", exc_info=True)
        if message and not silenced:      # (a bare take-down has nothing to say on the phone)
            await self._phone(key, message, raised)          # (held in quiet hours unless urgent: coord_extras.py, #365)
        elif not raised:
            self._phone_taken_down(key)                      # ... and one held meanwhile is not sent later

    async def _to_the_end(self, job: Coroutine[Any, Any, None]) -> None:
        """Noting that something was told, and telling it: one piece of work, which goes on when HomePower is stopped or reloaded half way.
        Noted and not sent, it would never be told (#1458)."""
        await asyncio.shield(self.hass.async_create_task(job))

    async def _phone_send(self, key: str, message: str, raised: bool) -> None:
        """The phone's part of an alert: the notify service and Pushover, each tried on its own."""
        from .core.routes import targets

        nid = f"homepower_alert_{key}"
        # who gets it (#418): the notify service (and Pushover when on), or the targets Settings names for this kind of message
        services, pushover = targets(getattr(self.settings, "notify_routes", {}), key, self.settings.notify_service, self.settings.pushover_on)
        async def one(svc: str) -> None:
            try:
                domain, name = svc.split(".", 1)
                note: dict[str, Any] = {"title": "HomePower", "message": message if raised else f"Resolved: {message}"}
                if name.startswith("mobile_app_"):
                    # the same tag: "Resolved" replaces the alert on the phone, buttons and all, rather than sitting beside it
                    note["data"] = {"tag": nid}
                    if raised:                                     # the phone app shows these as buttons on the notification
                        note["data"]["actions"] = self._phone_buttons(key)
                if domain == "notify" and not self.hass.services.has_service(domain, name) and (st := self.hass.states.get(svc)) is not None:
                    if st.state == "unavailable":              # (Home Assistant leaves it out without a word)
                        raise RuntimeError("it is unavailable")
                    name, note = "send_message", {"entity_id": svc, "title": note["title"], "message": note["message"]}      # a notify entity (#1092)
                await asyncio.wait_for(self.hass.services.async_call(domain, name, note, blocking=True), PHONE_TIMEOUT_S)
                await self._phone_ok(svc)
            except Exception as err:  # noqa: BLE001 - alerts never break the control loop; but the failure is said, once
                await self._phone_failed(svc, err)

        async def by_pushover() -> None:      # Pushover (#294)
            try:
                if await self._pushover(message if raised else f"Resolved: {message}", None if raised else -1, sent_to=services):
                    await self._phone_ok("Pushover")
            except Exception as err:  # noqa: BLE001 - as above
                await self._phone_failed("Pushover", err)
        # sent together (#418 may name several): one phone slow to answer holds the cycle up once, not once per phone
        await asyncio.gather(*(one(svc) for svc in services), *((by_pushover(),) if pushover else ()))

    async def pushover_test(self) -> dict[str, Any]:
        """Settings > Pushover > Test: one message, and which way it went."""
        if not await self._pushover("A test from HomePower: alerts reach this phone.", None):
            svc = self.pushover_service()
            if svc is not None:
                raise ValueError(f"Alerts already go to {svc} as the notify service above")
            raise ValueError("Pushover has nothing to send with: set up the Pushover integration, or type its user key and API token "
                             "here and save")
        return {"via": self.pushover_service() or "api"}

    async def pushover_sounds(self) -> dict[str, str]:
        """The sounds to pick from: Pushover's own, and with a typed API token the account's own sounds too."""
        from .core.pushover import SOUNDS, SOUNDS_URL, sound_names

        out = {k: k for k in SOUNDS if k}
        if self.settings.pushover_token:
            try:
                from urllib.parse import quote
                out.update(sound_names(await self._fetch_json(f"{SOUNDS_URL}?token={quote(self.settings.pushover_token)}")))
            except Exception as err:  # noqa: BLE001 - the built-in list still works
                # (only its kind: the error's text can carry the address asked for, which holds the API token)
                _LOGGER.debug("Pushover sounds unavailable (%s)", type(err).__name__)
        return out

    def pushover_service(self) -> str | None:
        """The Pushover integration's notify service ('notify.pushover'), when that integration is set up (#294): then its
        own keys are used and none need typing here."""
        try:
            if not self.hass.config_entries.async_entries("pushover"):
                return None
            names = sorted(n for n in (self.hass.services.async_services().get("notify") or {}) if "pushover" in n)
        except Exception:  # noqa: BLE001 - part of the live view, which must always be sent
            _LOGGER.debug("could not look for the Pushover integration", exc_info=True)
            return None
        return f"notify.{names[0]}" if names else None

    def _phone_buttons(self, key: str) -> list[dict[str, str]]:
        """The buttons on a phone alert: Pause and Hand back; with Settings > more buttons (#289) Snooze this alert for a day
        (one that can be snoozed), Backup now and Hold 2 h first (Android shows the first three)."""
        safe = [{"action": ACTION_PAUSE, "title": "Pause HomePower"}, {"action": ACTION_HAND_BACK, "title": "Hand back to Auto"}]
        if not self.settings.phone_actions:
            return safe
        snooze = [{"action": f"{ACTION_SNOOZE}{key}", "title": "Snooze a day"}] if ":" in key or key == "tariffdrift" else []
        return [*snooze, {"action": ACTION_BACKUP, "title": "Backup now"}, {"action": ACTION_HOLD, "title": "Hold 2 h"}, *safe]

    async def _pushover(self, message: str, priority: int | None = None, title: str = "HomePower", sent_to: list[str] | None = None) -> bool:
        """Send one message to Pushover: through its Home Assistant integration when that is set up, else straight to its API
        with the keys typed in Settings. False when there is nothing to send it with (or it already goes there as the notify
        service, or `sent_to`, where this message already went); RuntimeError with Pushover's words if it was not taken."""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        from aiohttp import ClientTimeout

        from .core.pushover import URL, payload, read_reply

        s = self.settings
        prio = s.pushover_priority if priority is None else priority
        svc = self.pushover_service()
        if svc is not None:
            if svc in ([s.notify_service] if sent_to is None else sent_to):
                return False                     # this message already goes to it as a notify service: not twice
            data: dict[str, Any] = {"priority": prio}
            if s.pushover_sound:
                data["sound"] = s.pushover_sound
            call: dict[str, Any] = {"title": title, "message": message[:1024], "data": data}
            if s.pushover_device.strip():
                call["target"] = [d.strip() for d in s.pushover_device.split(",") if d.strip()]
            await asyncio.wait_for(self.hass.services.async_call("notify", svc.split(".", 1)[1], call, blocking=True), PHONE_TIMEOUT_S)
            return True
        if not (s.pushover_user and s.pushover_token):
            return False
        form = payload(s.pushover_user, s.pushover_token, message, title, s.pushover_device, s.pushover_sound,
                       prio)
        async with async_get_clientsession(self.hass).post(URL, data=form, timeout=ClientTimeout(total=PHONE_TIMEOUT_S)) as resp:
            try:
                body = await resp.json(content_type=None)
            except ValueError:
                body = None
            read_reply(resp.status, body)
        return True

    # Each channel's failure is kept and said apart (#296): the notify service's and Pushover's, so two that fail together do
    # not take turns replacing one notice (said again at every alert), and each notice points at its own settings
    _FAILED = (("phone_failed", "homepower_phone_failed"), ("pushover_failed", "homepower_pushover_failed"))

    async def _phone_failed(self, svc: str, err: BaseException) -> None:
        """Alerts could not reach the phone (a mistyped service, a phone app removed): say so once on screen, where alerts still
        arrive, or the owner would wait for a power-cut alert that never comes."""
        why = err_words(err)
        key, nid = self._FAILED[svc == "Pushover"]
        if self._event_state.get(key) == svc:
            return
        self._event_state[key] = svc
        _LOGGER.warning("HomePower could not send an alert to %s: %s", svc, why)
        where = ("Settings > Pushover" if svc == "Pushover" else "Settings > Alerts > 'Also send alerts to'" if svc == str(self.settings.notify_service)
                 else "Settings > Alerts > 'Who gets which messages'")         # (a phone named only there, #418)
        try:
            await self.hass.services.async_call("persistent_notification", "create", {
                "title": "HomePower", "notification_id": nid,
                "message": f"Alerts could not be sent to {svc} ({why[:200]}). Check {where}; they still appear here in Home Assistant."})
        except Exception:  # noqa: BLE001
            _LOGGER.debug("could not say that phone alerts fail", exc_info=True)

    async def _phone_ok(self, svc: str | None = None) -> None:
        """Messages reach `svc` again (None: the notify service): its failure notice goes. Another service's stays while it is
        still used: as the notify service, or in who gets which messages (#294, #418)."""
        s = self.settings
        svc = str(s.notify_service) if svc is None else svc
        routed = {t for ts in (getattr(s, "notify_routes", None) or {}).values() for t in ts}
        notify_used = {str(s.notify_service)} | (routed - {"pushover"})
        push_used = {"Pushover"} if s.pushover_on or "pushover" in routed else set()
        for (key, nid), used in zip(self._FAILED, (notify_used, push_used), strict=True):
            failed = self._event_state.get(key)
            if failed is None or (failed != svc and failed in used):
                continue
            self._event_state.pop(key, None)
            try:
                await self.hass.services.async_call("persistent_notification", "dismiss", {"notification_id": nid})
            except Exception:  # noqa: BLE001
                _LOGGER.debug("could not take down the phone-alerts notice", exc_info=True)

    def alert_label(self, key: str) -> str:
        """An alert in words, for the list of silenced ones: what it is and which battery or meter."""
        kind, _, rest = key.partition(":")
        bats = {did: n for did, (n, _why) in dict(getattr(self.manager, "unusable", {}) or {}).items()}   # (no adapter: not read)
        bats.update({a.config.device_id: a.config.name for a in self.adapters})
        meters = {m["meter_id"]: meter_label(m["name"], solar_only(m)) for m, _s in getattr(self, "meters", [])}
        what = REPAIR_KINDS.get(kind, kind)
        if kind == "griddisagree":
            def one(k: str) -> str:
                return (bats.get(k[4:], k[4:]) if k.startswith("bat.") else meters.get(k[6:], k[6:]) if k.startswith("meter.")
                        else "your Glow display" if k == "glow" else "the grid reading in use")
            return f"{what}: " + " and ".join(one(k) for k in rest.split("|"))
        target, _, detail = rest.partition(":")
        who = bats.get(target) or meters.get(target) or target
        if kind == "pv" and detail:
            detail = f"PV{detail}"
        return " - ".join(x for x in (who, what, detail) if x)

    async def alert_suppressed(self, key: str, on: bool) -> None:
        """Silenced now: its notification and repair are taken down. Brought back while still active: shown again."""
        if on:
            await self._notify(key, "", False)
        elif key in self.alerts.active():
            await self._notify(key, self._alert_msgs.get(key) or self.alert_label(key), True)

    async def _check_events(self, now: datetime, now_s: float, actuals: dict[str, Actual], rates: RateTable | None) -> None:
        """Optional heads-up messages: battery full, battery low, cheap rate starting soon with a low battery."""
        s = self.settings
        fig = self._combined(self.shown_actuals())    # a battery whose read failed a moment ago still counts (no false "low")
        soc = fig["soc"]

        async def edge(key: str, active: bool, clear: bool, msg: str, done: str | None = None) -> None:
            # A dated heads-up (daily summary, cheap rate soon) replaces the last one of its kind: with the
            # date in the notification's id, a new one would be added every day and they would pile up.
            nid = "event_" + (key.split("_")[0] if key.startswith(("summary_", "cheap_")) else key)
            was = self._event_state.get(key, False)
            if active and not was:
                self._event_state[key] = True
                self._log("events", msg)
                await self._notify(nid, msg, True)
            elif was and clear:
                self._event_state[key] = False
                await self._notify(nid, msg if done is None else done, False)      # (the phone gets "Resolved: <done>"; "": nothing)

        today, tomorrow = f"{now:%Y%m%d}", f"{now + timedelta(days=1):%Y%m%d}"      # (tomorrow's: a cheap start just after midnight)
        for k in [k for k in self._event_state if k.startswith(("cheap_", "summary_", "tariff_", "digest_", "monthly_"))
                  and today not in k and tomorrow not in k and not k.startswith("tariff_m")]:
            del self._event_state[k]            # yesterday's once-a-day markers (the once-a-month tariff marker is cleaned up where it is set)
        at_time = now.time() >= (s.daily_summary_time or time(8, 0))
        for on, key, period, days_in, late, nid, text_of in (
                (s.weekly_digest, "week_sent", f"{now:%G-W%V}", now.weekday(), 3, "event_digest", self._weekly_digest),
                (s.monthly_report, "month_sent", f"{now:%Y-%m}", now.day - 1, 7, "event_monthly", self._monthly_text)):
            if not on:
                self._event_state.pop(key, None)
            elif message_due(self._event_state, key, period, days_in, at_time, late):
                text = text_of(now)
                self._log("events", text)
                await self._notify(nid, text, True)
        if f"tariff_{today}" not in self._event_state:
            self._event_state[f"tariff_{today}"] = True
            month = f"tariff_m{now:%Y%m}"
            try:
                flag = self.tariff_comparison(30)["monthly"]["cheaper_than_current"]
            except ValueError:
                flag = None
            if flag and not self._event_state.get(month):
                for k in [k for k in self._event_state if k.startswith("tariff_m") and k != month]:
                    del self._event_state[k]
                self._event_state[month] = True      # said once this month
                await self._notify(f"tariff_{flag['tariff']}", f"{flag['tariff']} would have been cheaper than {flag['current']} for the last {flag['months']} months running "
                                   f"(about {self.settings.currency}{flag['saved']:.2f} less in total), going by the usage HomePower recorded.", True)
        if s.daily_summary_time is not None:       # (yesterday's figures: sent with no battery read just now too)
            from .core.clock import since

            due = 0 <= since(now, s.daily_summary_time) < 1800      # within half an hour (real time) of the clock reading it
            await edge(f"summary_{now:%Y%m%d}", due, False, self._daily_summary(now, fig) if due else "")
        if soc is None:
            return
        # the level is of the batteries that read: one not reading is said, else a fuller one dropping out reads as "low" (#552)
        off = max(0, int(fig.get("total") or 0) - int(fig.get("online") or 0))
        lvl = f"{soc:g}%" + (f"; {off} {'battery' if off == 1 else 'batteries'} not reading" if off else "")
        # "Full" is 95%: many batteries stop at their own charge ceiling below 100, and one that reports a charge limit is full
        # at that (#1048). Switching a heads-up off clears it.
        full = min(95.0, (fig.get("full_pct") or 100) - 1)
        await edge("full", s.notify_full and soc >= full, not s.notify_full or soc < full - 7, f"The home battery is full ({lvl}).",
                   f"The home battery is no longer full ({lvl})." if s.notify_full else "")    # (switched off: just taken down)
        await edge("low", bool(s.notify_low_pct) and soc <= s.notify_low_pct, not s.notify_low_pct or soc > s.notify_low_pct + 5,
                   f"The home battery is low ({lvl}).",
                   f"The home battery is no longer low ({lvl})." if s.notify_low_pct else "")
        nxt = rates.minutes_to_cheap(now.time()) if rates is not None else None
        if s.notify_cheap_soon and nxt is not None:
            # marked with the date it starts on: one just after midnight is not said again as the day changes (#711)
            await edge(f"cheap_{today if nxt[1] > now.time() else tomorrow}_{nxt[1]:%H%M}", 0 < nxt[0] <= 30 and soc < s.cheap_soon_below_pct, False,
                       f"Cheap rate starts at {nxt[1]:%H:%M} and the home battery is at {lvl}.")     # (all of them, as "full" and "low" say)

    def _daily_summary(self, now: datetime, fig: dict[str, Any]) -> str:
        """One message a day: where the battery is and how yesterday went."""
        from .core.monthly import saved_text

        y = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        led, cur = self.ledger.days.get(y), self.settings.currency
        off = max(0, int(fig.get("total") or 0) - int(fig.get("online") or 0))       # the level is of those that read (#545)
        parts = [f"Home battery {fig['soc']:g}% ({fig['stored_kwh']:g} kWh stored"
                 + (f"; {off} {'battery' if off == 1 else 'batteries'} not reading)." if off else ").") if fig.get("soc") is not None
                 else "Home battery: no reading just now."]
        if led:
            parts.append(f"Yesterday: charged {led['charged']:.1f} kWh, discharged {led['discharged']:.1f} kWh, "
                         f"{saved_text(led['value'] - led['cost'], cur)}.")
        sc, ch = self.daily.self_consumption(y), self.daily.cheap_share(y)
        if sc is not None:
            parts.append(f"{sc:g}% of your solar was used at home.")
        if ch is not None:
            parts.append(f"{ch:g}% of grid energy was bought at the cheap rate.")
        if fig.get("runtime_h") is not None:
            who = "battery lasts" if int(fig.get("total") or 0) <= 1 else "batteries last"
            parts.append(f"At the current draw the {who} about {fig['runtime_h']:g} h.")
        try:
            parts += self._summary_extras(y)
        except Exception:  # noqa: BLE001 - the summary itself must still go out
            self._log_failure("summary extras", "could not add the alerts to the daily summary")
        return " ".join(parts)

    def _summary_extras(self, day: str) -> list[str]:
        """For the daily summary: the alerts happening now (not the silenced ones) and anything unusual about each
        battery's day (core/tracking.day_notes)."""
        from .core.tracking import day_notes

        out = []
        silenced = set(getattr(self.manager, "suppressed", {}))
        now_alerts = [self.alert_label(k) for k in sorted(self.alerts.active() - silenced)]
        if now_alerts:
            out.append("Alerts now: " + "; ".join(now_alerts) + ".")
        av, oc = getattr(self, "availability", None), getattr(self, "own_counters", None)
        for a in self.adapters:
            did = a.config.device_id
            avail = next((r for r in (av.view(did, 0.0, 3) if av else []) if r["day"] == day), None)
            counted = next((r for r in (oc.rows(did, 3) if oc else []) if r["day"] == day), None)
            out += day_notes(a.config.name, avail, counted)
        return out

    async def _end_snoozes(self) -> None:
        """A snoozed alert whose time is up comes back (shown at once if it is still happening)."""
        now = dt_util.now()
        for key, v in list(getattr(self.manager, "suppressed", {}).items()):
            until = v.get("until")
            if not until:
                continue
            try:
                end = datetime.fromisoformat(until)
                if end.tzinfo is None:
                    end = end.replace(tzinfo=now.tzinfo)    # saved without its time zone (an edited backup): local time
                done = end <= now
            except ValueError:
                done = True                     # a damaged time: the snooze ends rather than lasting for ever
            if done:
                try:
                    await self.manager.suppress_alert(key, False)
                except ValidationError:          # one that cannot be ended (damaged): dropped, the others still end (#650)
                    self.manager.suppressed.pop(key, None)

    async def _check_alerts(self, now_s: float, adapters: list[DeviceAdapter]) -> None:
        try:
            await self._end_snoozes()
        except Exception:  # noqa: BLE001
            self._log_failure("alerts snooze", "could not end the snoozed alerts")
        for a in adapters:
            try:
                did, name = a.config.device_id, a.config.name
                st = self._snap.devices.get(did)
                if st is None:
                    continue
                checks = {
                    f"offline:{did}": (bool(st.actual and not st.actual.online) and st.link == "offline", f"{name} is offline: HomePower cannot read it." + (f" {h}" if (h := self._offline_hint(a)) else ""), OFFLINE_ALERT_AFTER_S),
                    f"error:{did}": (st.last_error is not None, f"A command to {name} failed: {st.last_error}" if st.last_error
                                     else f"A command to {name} failed earlier and is working again.", 0),
                    f"unconfirmed:{did}": (st.unconfirmed >= UNCONFIRMED_ALERT_AFTER, f"{name} is not following HomePower's commands (not confirmed after {UNCONFIRMED_ALERT_AFTER} tries).", 0),
                    f"grid:{did}": (bool(st.actual and st.actual.off_grid), f"{name} reports the grid is down and is running the house itself. HomePower is not sending it commands until the grid is back."
                                    + (self._cover_text() if st.actual and st.actual.off_grid else ""), 0),
                    f"protect:{did}": (st.decision is Decision.SKIP_PROTECTED and not (st.actual and st.actual.off_grid), f"{name} has manufacturer protection active, so HomePower is not overriding it.", PROTECT_ALERT_AFTER_S),
                }
                act = st.actual
                watching = bool(act and act.online and did not in self.testing and not self.settings.dry_run
                                and a.config.extra.get("control_enabled", True) and not self.paused and not st.awaiting_confirm
                                and st.decision is not None and st.decision is not Decision.SKIP_PROTECTED)   # nothing was sent otherwise
                if watching and act is not None:        # (watching needs a reading)
                    tgt = st.desired.target_soc if st.desired else None
                    from .core.engine import own_charge_limit

                    own = own_charge_limit(act)
                    if own is not None:                 # it stops at its own charge limit (Solarbank): no higher is asked of it
                        tgt = own if tgt is None else min(tgt, own)
                    # a battery that says it can take no charge now (full at its own ceiling, or cold) is not ignoring HomePower
                    # (nor one asked for so little power, all a cold or nearly full battery offers, that it reads as not charging)
                    # (nor a cold one asked for full power to heat itself: that is watched on its own, #689)
                    wanted = (self._grid_charging(st) and act.avail_charge_w != 0 and did not in self.last_result.heating
                              and not (st.desired is not None and st.desired.power_w is not None and st.desired.power_w < 2 * CHARGING_W)
                              # (one charged to 100 % for its full charge has its own message, which says where to look, #1258)
                              and self.calibration.did != did)
                    stuck = self.charge_watch.stuck(did, wanted, act.soc, act.power_w, tgt, now_s)
                    leaking = self.hold_watch.leaking(did, st.desired is not None and st.desired.mode is Mode.HOLD and not act.off_grid,
                                                      act.soc, act.power_w, backup_port_w(act), now_s)
                else:
                    self.charge_watch.forget(did)
                    self.hold_watch.forget(did)
                    leaking = False
                    stuck = False                       # offline, being tested or not controlled: the alert (if raised) clears
                checks[f"stuck:{did}"] = (stuck, f"{name} was told to charge but is not charging (no power and no rise in charge for "
                                                 f"{int(self.charge_watch.after_s // 60)} min). "
                                                 + ((act.not_charging if act is not None else None) or "Check the battery's own app for a mode or schedule overriding HomePower."), 0)
                checks[f"nothold:{did}"] = (leaking, f"{name} was told to hold its charge but goes on discharging. Check the battery's own app for "
                                                     "a mode or schedule overriding HomePower, and run Test control on the Inverters tab.", 0)
                if a.config.extra.get("driver") in ("ecoflow_stream", "ecoflow_modbus"):
                    checks[f"gridsign:{did}"] = (act is not None and act.online and grid_sign_mismatch(self.last_grid, act.grid_w),
                                                 f"{name}'s grid reading ({act.grid_w:g} W) points the opposite way to your grid meter ({self.last_grid:g} W). "
                                                 "One of them is reversed or measures a different point: check the sensor in Settings > Grid meter and its 'Sensor is positive when exporting' box."
                                                 if self.last_grid is not None and act and act.grid_w is not None else "", 600)
                helpful = bool(getattr(self.settings, "alarm_help", False))
                for text in X1_ALARMS.values():     # alarms the X1 itself reports (a failed meter or inverter link, ...)
                    # (in plain words, with what to do, with Settings > alarm help on: #417)
                    checks[f"alarm:{did}:{text}"] = (bool(act and text in act.alarms), with_help(name, text, helpful), 0)
                # a battery's own status reading Fault (every Anker model reports it), with alarm help on (#417): switched off, the
                # alert clears rather than standing for good
                checks[f"alarm:{did}:{FAULT}"] = (bool(helpful and act and act.online and act.status == FAULT),
                                                  with_help(name, FAULT, True), 60)
                # an X1 handed back to a mode the Anker app runs: writing the mode back does not start the app's schedule again
                # (afewyards/anker-x1-ha, firmware 1.0.19.16), and the X1 still reads that mode, so nothing can tell: say so
                if a.config.extra.get("house_meter"):
                    from time import monotonic
                    from .drivers.anker import APP_RUN_MODES, HANDBACK_NOTE_S

                    hb = getattr(getattr(a, "driver", None), "app_mode_handback", None)
                    on = hb is not None and monotonic() - hb[1] < HANDBACK_NOTE_S
                    checks[f"handback:{did}"] = (on, f"{name} was handed back to its {APP_RUN_MODES.get(hb[0], 'own')} mode. On the X1 that "
                                                 "does not start the Anker app's schedule again: open the Anker app and choose the mode there "
                                                 "(until then it runs as self-consumption)." if on and hb
                                                 else f"{name}: the reminder to choose its mode again in the Anker app has ended.", 0)
                # (a new firmware version is said once, by the firmware log: coord_accounting._watch_firmware, #449)
                oc = getattr(self, "own_counters", None)
                gap = oc.gap(did, dt_util.now().strftime("%Y-%m-%d")) if oc is not None else None
                checks[f"countgap:{did}"] = (gap is not None, f"{name}: {gap}" if gap else f"{name}'s own energy counters add up again.", 0)
                weak = self.health.degraded(did)
                checks[f"health:{did}"] = (weak is not None, f"{name}: {weak}" if weak else f"{name}'s round-trip efficiency is back to usual.", 0)
                if act and act.online:
                    self.grid_events.observe(did, name, act.off_grid, dt_util.now(), act.soc)
                    self.trend.update(dt_util.now().strftime("%Y-%m-%d"), did, act.inner_temp_c if act.inner_temp_c is not None else act.temp_c, act.pack_v)
                if act and act.online:
                    self.capacity.observe(did, dt_util.now().strftime("%Y-%m-%d"), now_s, act.soc, act.power_w, a.config.caps.capacity_wh)
                low = self.capacity.warning(did, a.config.caps.capacity_wh, act.soh if act else None)
                checks[f"capacity:{did}"] = (low is not None, f"{name}: {low}" if low else f"{name} holds what it should again.", 0)
                drift = self.trend.warning(did, dt_util.now().strftime("%Y-%m-%d"))
                checks[f"trend:{did}"] = (drift is not None, f"{name}: {drift}" if drift else f"{name}'s temperature and pack voltages are no longer beyond what has been usual for it lately.", 0)
                if a.config.extra.get("house_meter") or did in self.pv_health.used:   # X1 / EcoFlow: a solar string dead or clearly weaker than usual
                    pv = self.pv_health.warnings(did, dt_util.now().strftime("%Y-%m-%d"), now_s)
                    for n in range(1, 9):
                        checks[f"pv:{did}:{n}"] = (n in pv, f"{name}: {pv.get(n, f'PV{n} is producing normally again')}.", 0)
                unread = act is None or not act.online
                for key, (active, msg, after) in checks.items():
                    kind = key.split(":", 1)[0]
                    if (unread and kind in REPORTED_KINDS) or (kind == "grid" and act is not None and act.off_grid is None):
                        continue      # what the battery itself reports, and it is not answering: no news is not "resolved" (#733)
                    ev = self.alerts.observe(key, active, now_s, after)
                    if ev:
                        self._log_alert(did, key, ev, msg)
                        await self._notify(key, msg, ev == "raised")
            except Exception:  # noqa: BLE001 - one battery whose alerts cannot be worked out must not silence the others
                self._log_failure(f"alerts {a.config.device_id}", "could not check the alerts of battery %s", a.config.device_id)
        try:
            await self._check_unusable(now_s)
        except Exception:  # noqa: BLE001
            self._log_failure("alerts unusable", "could not check the batteries whose settings cannot be used")
        await self._check_meter_alerts(now_s)
        try:
            await self._check_grid_sources(now_s)
        except Exception:  # noqa: BLE001 - a comparison of readings must never stop the alerts
            self._log_failure("alerts grid sources", "could not compare the grid readings")
        try:
            await self._check_meters_reversed(now_s)
        except Exception:  # noqa: BLE001
            self._log_failure("alerts meter direction", "could not check which way the meters read")

    async def _check_unusable(self, now_s: float) -> None:
        """A stored battery whose saved settings no longer pass (damaged, or a check added since) is neither read nor
        controlled: say so, rather than leave it on the Inverters tab looking merely unread."""
        bad = dict(getattr(self.manager, "unusable", {}) or {})
        for key in sorted({f"unusable:{d}" for d in bad} | {k for k in self.alerts.active() if k.startswith("unusable:")}):
            did = key.split(":", 1)[1]
            if did not in bad and did not in getattr(self.manager, "devices", {}):
                for k in self.alerts.forget(key):          # deleted rather than put right: its alert just goes
                    await self._notify(k, "", False)
                continue
            name, why = bad.get(did) or (next((a.config.name for a in self.adapters if a.config.device_id == did), did), "")
            msg = (f"{name} cannot be used: {why}. HomePower is not reading or controlling it. Open it on the Inverters tab, "
                   "correct that and save it again." if did in bad else f"{name}'s settings can be used again.")
            ev = self.alerts.observe(key, did in bad, now_s, 0)
            if ev:
                self._log_alert(did, key, ev, msg)
                await self._notify(key, msg, ev == "raised")

    def _grid_is_counter(self) -> bool:
        """Is the grid reading in use worked out from a kWh counter (your sensor, or Glow's usage)? Then it is an average over
        minutes, and comparing it with a battery's or meter's reading of the moment would find differences that are not there."""
        ent = str(getattr(self, "grid_source", "") or "")
        st = self.hass.states.get(ent) if ent else None
        return unit_key(st.attributes.get("unit_of_measurement") if st is not None else "") in _ENERGY_KWH

    def _sample_grid_sources(self, now_s: float, found: dict[str, tuple[str, float]]) -> None:
        """An hour of the whole-house grid readings side by side, one sample every 30 s (Diagnostics: which one is right)."""
        samples: list[tuple[float, dict[str, float]]] = self.__dict__.setdefault("_grid_samples", [])
        if len(found) < 2 or (samples and now_s - samples[-1][0] < 30):
            return
        samples.append((now_s, {k: w for k, (_n, w) in found.items()}))
        self._grid_names.update({k: n for k, (n, _w) in found.items()})
        while samples and samples[0][0] < now_s - 3600:
            samples.pop(0)

    def grid_compare(self) -> dict[str, Any]:
        """Diagnostics: which whole-house grid reading is right (core/sanity.judge_grid_sources) over the last hour."""
        key = str(getattr(self, "grid_source_key", "") or "")
        prefer = "glow" if key == "glow" else key if key.startswith(("bat.", "cloud.", "meter.")) else "inuse" if key == "sensor" else None
        view = judge_grid_sources([s for _t, s in self.__dict__.get("_grid_samples", [])], self._grid_names, prefer, self._grid_flipped())
        off = {f"meter.{m}" for m in self._meters_not_whole_house()}      # (coord_inputs: passed over for the grid, #630)
        for x in view["sources"]:
            if x["key"] in off:
                x["verdict"] += " (HomePower leaves it out of the grid reading meanwhile)"
        return view

    def _grid_flipped(self) -> set[str]:
        """The whole-house grid readings set to read reversed now (core/sanity.reverse_fix): a smart meter whose grid part has
        Reverse ticked, and "inuse" while the grid sensor is set positive when exporting."""
        out = {f"meter.{m['meter_id']}" for m, _src in getattr(self, "meters", [])
               if any(c.get("role") == "grid" and c.get("invert") for c in (m.get("channels") or []))}
        if getattr(self, "grid_source_key", "") == "glow":
            out.add("inuse.glow")        # the Glow cloud sensor in use: never read turned round, whatever the setting says
        elif getattr(self.settings, "grid_invert", False):
            out.add("inuse")
        return out

    async def _check_grid_sources(self, now_s: float) -> None:
        """Readings that should all be the house's grid power and clearly disagree, for 10 minutes running: at least one of
        them measures something else (a battery that only sees its own socket, an X1 on another building's supply). Only
        readings taken this cycle count (a battery whose reads are failing is shown with its last reading for a while: that
        is no reading to compare). With three or more, the one that disagrees with all the others (which agree) is named on
        its own; otherwise each disagreeing pair is an alert. Each says which reading HomePower is using."""
        found: dict[str, tuple[str, float]] = {}            # source key -> (name, watts)
        snap = getattr(self, "_snap", None)
        fresh = {did: st.actual for did, st in (snap.devices.items() if snap is not None else ()) if st.actual is not None and st.actual.online}
        names = {x.config.device_id: x.config.name for x in getattr(self, "adapters", [])}
        for did, a in self._house_batteries(fresh, True):
            if a.grid_w is not None and did in names:
                found[f"bat.{did}"] = (names[did], a.grid_w)
        for m, _src in list(getattr(self, "meters", [])):
            r = getattr(self, "meter_readings", {}).get(m["meter_id"])
            if (r is not None and r.online and r.grid_w is not None and not (r.error or "").startswith("last reading kept")
                    and not r.info.get("averaged")):      # worked out from a kWh counter: an average, not comparable with a moment
                found[f"meter.{m['meter_id']}"] = (meter_label(m["name"]), r.grid_w)
        using, key_used = str(getattr(self, "grid_source", "") or ""), str(getattr(self, "grid_source_key", "") or "")
        live = self.glow_local.reading() if getattr(self, "glow_local", None) is not None else None
        if live is not None:
            found["glow"] = ("Glow display", live[0])     # the supplier's own meter, live: compared (and the reference) in use or not
        age = getattr(self, "grid_age_s", None)
        if (self.last_grid is not None and key_used in ("sensor", "glow") and (age is None or age <= 120)
                and not (key_used == "glow" and "glow" in found)
                and not self._grid_is_counter()):
            found["inuse"] = (using, self.last_grid)            # your own sensor (Glow only while it is up to date)
        self._sample_grid_sources(now_s, found)
        self.grid_found = found                            # (the meter direction check, next, looks at these too)
        keys = sorted(found)
        apart = {(k1, k2) for i, k1 in enumerate(keys) for k2 in keys[i + 1:] if readings_disagree(found[k1][1], found[k2][1])}

        def pair(a: str, b: str) -> tuple[str, str]:
            return (a, b) if a < b else (b, a)

        odd = [k for k in keys if len(keys) >= 3 and all(pair(k, o) in apart for o in keys if o != k)
               and all(k in p for p in apart)]
        want: dict[str, str] = {}                          # alert key -> message while it lasts
        mirror: set[str] = set()                           # the pairs that are each other turned round (one reversed)
        use_txt = f"HomePower is using {using or 'neither'}."
        fix = ('For a battery that only measures itself or another building, set Inverters > a battery > Edit > Limits > "Does this battery\'s '
               'meter measure the whole house?" to No; or put the right source first in Settings > Grid meter.')
        meter_fix = (" For a smart meter that is not on the grid connection (it measures the house's own supply or a circuit), edit it "
                     "on the Meters tab and set that part to House use or A circuit: it is then no grid reading.")
        if odd:
            k = odd[0]
            others = ", ".join(f"{found[o][0]} ({found[o][1]:+.0f} W)" for o in keys if o != k)
            if all(mirror_images(found[k][1], found[o][1]) for o in keys if o != k):
                # the others' power, turned round: this one reads the wrong way round, it does not measure somewhere else
                mirror.add(f"griddisagree:{k}")
                want[f"griddisagree:{k}"] = (f"{found[k][0]} ({found[k][1]:+.0f} W) has read the opposite way to the other readings of your "
                                             f"house's grid for 10 minutes ({others}): it reads the wrong way round. To fix it, "
                                             f"{reverse_fix(k, self._grid_flipped())}. {use_txt}")
            else:
                want[f"griddisagree:{k}"] = (f"{found[k][0]} ({found[k][1]:+.0f} W) has disagreed for 10 minutes with the other readings of "
                                             f"your house's grid, which agree: {others}. It probably does not measure the whole house. {use_txt} {fix}"
                                             + (meter_fix if k.startswith("meter.") else ""))
        else:
            for k1, k2 in sorted(apart):
                (n1, w1), (n2, w2) = found[k1], found[k2]
                if mirror_images(w1, w2):          # the same power, one turned round: a reversed reading, not another place
                    mirror.add(f"griddisagree:{k1}|{k2}")
                    why = ("they are mirror images of each other, so one of them reads the wrong way round (change Reverse on a smart "
                           "meter's grid part, or 'positive when exporting' for your grid sensor in Settings > Grid meter: tick it, "
                           "or untick it if it is ticked).")
                else:
                    why = "at least one of them does not measure the whole house."
                want[f"griddisagree:{k1}|{k2}"] = (f"{n1} ({w1:+.0f} W) and {n2} ({w2:+.0f} W) should both be your house's grid reading but "
                                                   f"have disagreed for 10 minutes: {why} {use_txt}" + ("" if "mirror" in why else f" {fix}")
                                                   + ("" if "mirror" in why or not (k1 + k2).count("meter.") else meter_fix))
        self.grid_mirror = mirror
        # a reading missed for a moment is not one that agrees: the alert (or its 10 minutes so far) stands while a reading it was
        # judged by is missing, for as long as it took to raise it; one no longer set up as the house's grid is not waited for (#733)
        seen: dict[str, tuple[float, frozenset[str]]] = self.__dict__.setdefault("_disagree_seen", {})
        seen.update({k: (now_s, frozenset(keys)) for k in want})
        still = {f"bat.{x.config.device_id}" for x in getattr(self, "adapters", []) if self._measures_house(x.config)}
        still |= {f"meter.{m['meter_id']}" for m, _src in getattr(self, "meters", []) if any(c.get("role") == "grid" for c in m.get("channels") or [])}
        still |= {"glow", "inuse"}
        for key in sorted(set(want) | {k for k in self.alerts.keys() if k.startswith("griddisagree:")}):
            try:
                active = key in want
                at, judged = seen.get(key, (-1e18, frozenset()))
                gone = judged - set(found)
                if not active and gone & still and now_s - at < 600:
                    continue
                ev = self.alerts.observe(key, active, now_s, 600)
                if not active:
                    seen.pop(key, None)
                if ev:
                    msg = (want[key] if active else "The house's grid readings can no longer be compared: not all of them give a reading." if gone
                           else "The house's grid readings agree again.")
                    self._log_alert("grid", key, ev, msg)
                    await self._notify(key, msg, ev == "raised")
            except Exception:  # noqa: BLE001 - one alert that cannot be sent must not stop the others
                self._log_failure(f"alerts {key}", "could not send the grid-reading alert %s", key)

    async def _on_action(self, event: Event) -> None:
        """A button on a HomePower phone notification was tapped."""
        action = (event.data or {}).get("action")
        try:
            if action == ACTION_PAUSE:
                await self.manager.set_paused(True)
                self._log("events", "paused from a notification button")
            elif action == ACTION_HAND_BACK:
                await self.manager.set_paused(True)          # paused first: stay handed back, and no cycle forces one in between
                await self.release_all(force=True)
                self._log("events", "batteries handed back and HomePower paused from a notification button")
            elif not self.settings.phone_actions or not isinstance(action, str):
                return                                          # (the more buttons are switched off: an old notification's do nothing)
            elif action.startswith(ACTION_SNOOZE):
                await self.manager.suppress_alert(action[len(ACTION_SNOOZE):], True, 24)
                self._log("events", "an alert snoozed for a day from a notification button")
            elif action == ACTION_BACKUP:
                await self.manager.set_backup(True)
                self._log("events", "backup mode switched on from a notification button")
            elif action == ACTION_HOLD:
                from .core.models import Desired, Mode
                try:
                    self.set_override(None, Desired(Mode.HOLD), 120)
                except ValueError as err:       # safe mode, or every battery monitor-only: said in the log, not a stack trace
                    self._log("events", f"the notification button's hold did nothing: {err}")
                    return
                await self.async_request_refresh()
                self._log("events", "every battery HomePower controls held for 2 hours from a notification button"
                          + ("" if self._sends() else ": paused or a test run, so nothing is sent to it until that ends"))
        except Exception:  # noqa: BLE001 - a button must never break the control loop
            _LOGGER.warning("notification action failed", exc_info=True)
