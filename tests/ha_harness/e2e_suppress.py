"""Suppressing one alert for one battery: nothing is sent for it (notification, Repairs, phone) while the same alert on
another battery still is; the list survives a restart; Unsuppress shows it again; removing the battery forgets it."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.dirname(__file__)]

import asyncio, time
import conftest  # noqa: F401
import _harness  # noqa: F401
import _home
from custom_components.homepower.manager import HomePowerManager


async def main():
    h = await _home.Home().start(batteries=("x1", "b"))
    hass, mgr, coord = h.hass, h.mgr, h.coord
    sent = []
    for svc in ("create", "dismiss"):
        hass.services.async_register("persistent_notification", svc, lambda call, s=svc: sent.append((s, call.data.get("notification_id"), call.data.get("message"))))
    hass.services.async_register("notify", "phone", lambda call: sent.append(("phone", None, call.data.get("message"))))
    coord.apply_settings({**coord.config_entry.options, "notify_service": "notify.phone"})
    from homeassistant.helpers import issue_registry as ir
    await ir.async_load(hass)
    issues = lambda: {i for (d, i) in ir.async_get(hass).issues if d == "homepower"}

    alarm = "Meter communication failure"
    kx, kb = f"alarm:x1:{alarm}", f"alarm:b:{alarm}"
    t = time.monotonic()

    async def raise_(key, msg):
        coord.alerts.observe(key, True, t, 0)
        await coord._notify(key, msg, True)
        await hass.async_block_till_done()

    await raise_(kx, f"X1 reports: {alarm}.")
    assert issues() and any(s == "phone" and alarm in m for s, _i, m in sent), (issues(), sent)
    # suppressed: taken down at once (its repair goes), and gone from the panel's banners; listed with its battery
    sent.clear()
    await mgr.suppress_alert(kx, True)
    await hass.async_block_till_done()
    assert not issues(), issues()
    assert not any(s == "phone" for s, _i, _m in sent), "a take-down says nothing on the phone"
    v = coord.view()
    assert kx not in v["alerts"] and [x["key"] for x in v["suppressed"]] == [kx] and v["suppressed"][0]["active"], v["suppressed"]
    assert v["suppressed"][0]["label"] == f"X1 - battery alarm - {alarm}", v["suppressed"][0]["label"]
    # raised again while suppressed (a restart raises everything again): nothing at all
    sent.clear()
    await raise_(kx, f"X1 reports: {alarm}.")
    assert not issues() and not any(s in ("create", "phone") for s, _i, _m in sent), (issues(), sent)
    # its line in the event log says it is silenced, so it does not read as new after a restart (#635); another's does not
    assert coord._alert_line(kx, "raised", "m") == "ALERT (silenced): m" and coord._alert_line(kb, "raised", "m") == "ALERT: m"
    assert coord._alert_line(kx, "cleared", "m") == "resolved: m"
    # one that comes and goes is written once a day, in short, so it does not push everything else out of the log (#775)
    def lines():
        return [e[2] for e in coord._snap.events if e[1] == "who"]
    for _ in range(3):
        coord._log_alert("who", kx, "raised", "It is so. Do this about it.")
        coord._log_alert("who", kx, "cleared", "It is so. Do this about it.")
    assert lines() == ["ALERT (silenced): It is so", "resolved: It is so"], lines()
    coord._silent_lines[kx] = (coord._silent_lines[kx][0] - 90000, False)                # a day later
    coord._log_alert("who", kx, "raised", "It is so. Do this about it.")
    assert len(lines()) == 3, lines()
    for _ in range(2):
        coord._log_alert("who", kb, "raised", "B. More.")                                # not silenced: always, and whole
    assert lines()[3:] == ["ALERT: B. More."] * 2, lines()
    # ...and the same alarm on another battery is not suppressed
    await raise_(kb, f"B reports: {alarm}.")
    assert issues() and any(s == "phone" and m.startswith("B reports") for s, _i, m in sent), sent
    assert kb in coord.view()["alerts"]
    # cleared while suppressed: no "Resolved" on the phone either
    sent.clear()
    coord.alerts.observe(kx, False, t + 1, 0)
    await coord._notify(kx, f"X1 reports: {alarm}.", False)
    await hass.async_block_till_done()
    assert not any(s == "phone" for s, _i, _m in sent), sent
    print("suppress : one battery's alert silenced everywhere; the same alert on another battery still shown")

    # kept over a restart
    again = HomePowerManager(hass); await again.async_load()
    assert kx in again.suppressed and again.suppressed[kx]["label"].startswith("X1"), again.suppressed

    # unsuppressed while still active: shown again, with its message
    await raise_(kx, f"X1 reports: {alarm}.")
    sent.clear()
    await mgr.suppress_alert(kx, False)
    await hass.async_block_till_done()
    assert kx in coord.view()["alerts"] and not coord.view()["suppressed"]
    assert any(s == "phone" and m == f"X1 reports: {alarm}." for s, _i, m in sent), sent
    print("unsuppress: brought back, and shown again while it is still active")

    # snoozed: silenced for a while, then back by itself (shown again at once, as it is still happening)
    await mgr.suppress_alert(kx, True, hours=24)
    assert mgr.suppressed[kx]["until"] and coord.view()["suppressed"][0]["until"], mgr.suppressed[kx]
    sent.clear()
    await coord._end_snoozes()
    assert kx in mgr.suppressed, "not yet: a day has not passed"
    mgr.suppressed[kx]["until"] = "2020-01-01T00:00+00:00"
    await coord._end_snoozes()
    await hass.async_block_till_done()
    assert kx not in mgr.suppressed and any(s == "phone" and alarm in (m or "") for s, _i, m in sent), sent
    mgr.suppressed["alarm:x1:junk"] = {"label": "x", "at": "", "until": "not a time"}
    await coord._end_snoozes()
    assert "alarm:x1:junk" not in mgr.suppressed, "a damaged time ends the snooze"
    mgr.suppressed["alarm:x1:nozone"] = {"label": "x", "at": "", "until": "2020-01-01T00:00"}      # an edited backup: no time zone
    mgr.suppressed["alarm:x1:later"] = {"label": "x", "at": "", "until": "2999-01-01T00:00"}
    await coord._end_snoozes()
    assert "alarm:x1:nozone" not in mgr.suppressed and "alarm:x1:later" in mgr.suppressed, "a time without a zone is local time"
    mgr.suppressed.pop("alarm:x1:later")
    # a key that cannot name an alert (a damaged file), its snooze over: dropped, and the snoozes after it still end (#650)
    mgr.suppressed["junk"] = {"label": "x", "at": "", "until": "2020-01-01T00:00+00:00"}
    mgr.suppressed["alarm:x1:after"] = {"label": "x", "at": "", "until": "2020-01-01T00:00+00:00"}
    await coord._end_snoozes()
    assert "junk" not in mgr.suppressed and "alarm:x1:after" not in mgr.suppressed, mgr.suppressed
    saved = {"suppressed": {"junk": {"until": ""}, "": {}, "alarm:x1:k": {"label": "K"}}}

    async def load():
        return saved
    keep, again._store.async_load = again._store.async_load, load
    await again.async_load()
    assert list(again.suppressed) == ["alarm:x1:k"], again.suppressed          # only keys that can name an alert are kept
    again._store.async_load = keep
    print("snooze   : silenced for a while, back by itself")

    # renamed: the list shows its new name
    await mgr.suppress_alert(kx, True)
    await mgr.save_device({**mgr.devices["x1"], "name": "Garden X1"})
    assert coord.view()["suppressed"][0]["label"].startswith("Garden X1 - battery alarm"), coord.view()["suppressed"]
    # a battery removed: its suppressed alerts go with it, a disagreement it was part of too; an unknown key is refused
    kd = "griddisagree:bat.b|bat.x1"
    await mgr.suppress_alert(kd, True)
    await mgr.suppress_alert("alarm:b:Other", True)
    await mgr.delete_device("x1")
    assert kx not in mgr.suppressed and kd not in mgr.suppressed and "alarm:b:Other" in mgr.suppressed, mgr.suppressed
    for junk in ("nonsense", "offline:" + "x" * 300):        # (as long as a restored backup allows, and no longer)
        try:
            await mgr.suppress_alert(junk, True)
        except Exception as err:
            assert "unknown alert" in str(err), err
        else:
            raise AssertionError(f"accepted: {junk[:20]}")       # (raised in the try, its own words would pass the check above)
    print("forget   : removing the battery forgets its suppressed alerts")

    # kept in a backup, and put back by a restore (added to any already suppressed); junk in the file is ignored
    exp = mgr.export_all({})
    assert "alarm:b:Other" in exp["suppressed"], exp["suppressed"]
    mgr.suppressed.clear()
    exp["suppressed"]["junk"] = "not a dict"
    await mgr.import_all(exp, None)
    assert set(mgr.suppressed) == {"alarm:b:Other"}, mgr.suppressed
    print("backup   : the suppressed alerts are in the backup and restored")

    await h.stop()
    print("E2E SUPPRESS OK")


asyncio.run(main())
