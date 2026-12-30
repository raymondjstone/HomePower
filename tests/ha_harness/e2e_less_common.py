"""The less common paths that nothing else reaches: prices that have run out, records saved by older versions, one battery's
command failing, HomePower unloaded while a dialog or the panel is open, a removed battery's X1 limit bookkeeping, a
what-if with no battery sizes to work with."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import datetime as dtm
from types import SimpleNamespace

from homeassistant.data_entry_flow import AbortFlow
from homeassistant.util import dt as dt_util

from custom_components.homepower import config_flow, options_flow
from custom_components.homepower import websocket_api as H
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower.core.insights import IMPOSSIBLE_HALF_HOUR_KWH
from custom_components.homepower.core.models import Desired, Mode
from custom_components.homepower.core.rates import RateTable, Slot
from custom_components.homepower.core.serde import ValidationError


def raw(fn):
    """The handler's own code, without Home Assistant's decorators (admin check, scheduling)."""
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    return fn


async def main():
    h = await _home.Home().start(batteries=("a", "b"))
    hass, mgr, coord = h.hass, h.mgr, h.coord
    now = dt_util.utcnow()

    # ---- prices that have run out (the supplier's feed stopped): nothing is judged against prices that are not there
    hour = dtm.timedelta(hours=1)
    gone = RateTable(slots=[Slot(now - 3 * hour, now - 2 * hour, 0.10)])
    real_exp, coord._export_price_now = coord._export_price_now, lambda rates, at: 0.15     # export would pay 15p now
    assert coord._export_better(gone, now) is False, "export judged against a price that is not there"
    coord._export_price_now = real_exp
    keep = int(coord.settings.export_keep_pct or 0)
    assert coord._export_keep_pct(gone, now) == keep                     # the user's own setting still holds
    assert coord._cycling("a", gone, now) is None
    one = RateTable(slots=[Slot(now, now + hour, 0.10)])
    assert coord._cycling("a", one, now) is None                          # one price is no spread to store across
    # ---- what paid export leaves for the house is on top of the battery's own backup reserve, where it stops (#1153)
    later = RateTable(slots=[Slot(now, now + 2 * hour, 0.30), Slot(now + 2 * hour, now + 3 * hour, 0.10)])
    kept_back, usual = mgr.kept_back, coord.profile.expected_wh
    coord.profile.expected_wh = lambda *a, **k: 1000.0
    levels = []
    for own in (0, 40):
        mgr.kept_back = lambda did, own=own: own
        levels.append(coord._export_keep_pct(later, now))
    low = coord.adapters[0].config.caps.min_soc
    assert low < levels[0] < 40 and levels[1] == levels[0] - low + 40, levels
    mgr.kept_back, coord.profile.expected_wh = kept_back, usual
    print("prices   : run out: no export judgement, the user's keep level, no cycling figure")

    # ---- a sensor that gives only the price now (a smart meter's rate) and cheap hours typed in: the hours say what is cheap
    # (else the cheap-rate share, the month's "at the cheap rate" and diverting at the cheap rate never knew)
    local = dt_util.now().replace(hour=12, minute=0, second=0, microsecond=0)
    noon = Slot(local, local + dtm.timedelta(minutes=30), 0.2886)
    typed = RateTable(slots=[noon], offpeak_start=dtm.time(23, 30), offpeak_end=dtm.time(7, 30))
    assert coord._is_cheap(typed, local, 0.2886) is False                                   # noon: not in 23:30-07:30
    assert coord._is_cheap(typed, local.replace(hour=2), 0.2886) is True                    # 02:00: in it
    assert coord._is_cheap(RateTable(slots=[noon]), local, 0.2886) is None                  # no hours, no prices: unknown
    print("prices   : a price-now sensor and typed cheap hours: the hours say what is cheap")

    # ---- records saved by an older version: today's savings start again; impossible solar is taken out on loading
    today = dt_util.now().strftime("%Y-%m-%d")
    yesterday = (dt_util.now() - dtm.timedelta(days=1)).strftime("%Y-%m-%d")
    mgr.ledger_days = {today: {"saved": 1.5}, yesterday: {"saved": 2.0}}
    mgr.ledger_stores = None                                              # (a version that booked charging when charging)
    pv = [0.0] * 48
    pv[24] = IMPOSSIBLE_HALF_HOUR_KWH + 10                                # 120 kW for half an hour: a misread
    pv[25] = 1.0
    mgr.usage_data = {yesterday: {"imp": [0.0] * 48, "exp": [0.0] * 48, "load": [0.5] * 48, "pv": pv}}
    mgr.daily_data = {yesterday: {"pv": IMPOSSIBLE_HALF_HOUR_KWH + 11, "export": 0, "import": 0, "import_cheap": 0, "import_known": 0}}
    c2 = HomePowerCoordinator(hass, h.entry, mgr, *mgr.build())
    try:
        assert today not in c2.ledger.days and yesterday in c2.ledger.days, c2.ledger.days
        assert c2.usage.days[yesterday]["pv"][24] == 0.0 and c2.usage.days[yesterday]["pv"][25] == 1.0
        assert abs(c2.daily.days[yesterday]["pv"] - 1.0) < 1e-9, c2.daily.days[yesterday]
        assert abs(c2.meter.totals.get("pv_wrong", 0) - (IMPOSSIBLE_HALF_HOUR_KWH + 10)) < 1e-9, c2.meter.totals
    finally:
        await c2.async_close()
    print("loading  : older savings method restarts today; impossible solar is removed and remembered")

    # ---- one battery's command fails: the other's still goes out, and the failure is kept on the battery, not raised
    sent = []
    a_drv, b_drv = (next(x for x in coord.adapters if x.config.device_id == d) for d in ("a", "b"))
    real_a, real_b = a_drv.apply, b_drv.apply

    async def broken(desired):
        raise ConnectionError("battery a went away mid-command")

    async def fine(desired):
        sent.append(desired.mode)
        return await real_b(desired)

    a_drv.apply, b_drv.apply = broken, fine
    coord.set_override(["a", "b"], Desired(Mode.CHARGE, 500), 30)
    await coord.async_refresh()
    assert coord.last_update_success and sent, ("one battery's failure stopped the cycle or the other's command", sent)
    assert "went away" in (coord._snap.devices["a"].last_error or ""), coord._snap.devices["a"].last_error
    a_drv.apply = real_a

    # and something unexpected escaping the command handling itself (not the battery): the cycle still finishes
    sent.clear()
    real_av = coord._apply_and_verify

    async def av(a, st, want, diffs, again=False):
        if a.config.device_id == "a":
            raise RuntimeError("bookkeeping bug")
        return await real_av(a, st, want, diffs, again)

    coord._apply_and_verify = av
    for st in coord._snap.devices.values():
        st.last_apply = None                                             # (past the retry cooldown)
    coord.set_override(["a", "b"], Desired(Mode.DISCHARGE, 400), 30)
    await coord.async_refresh()
    assert coord.last_update_success and Mode.DISCHARGE in sent, ("an escaping error stopped the cycle", sent)
    coord._apply_and_verify, b_drv.apply = real_av, real_b
    coord.clear_override(["a", "b"])
    await coord.async_refresh()
    print("commands : one battery's failing command, or an error escaping its handling, does not stop the other's")

    # ---- a battery that leaves the set-up some other way than deleting (a restore, a reload) takes HomePower's record of the
    # X1 limits it set with it (deleting takes them off the battery first, which clears them already)
    coord._event_state.update({"x1lim:b:export:3000": True, "x1lim:bb:export:3000": True})
    adapters, schedules, goals = mgr.build()
    coord.set_config([x for x in adapters if x.config.device_id != "b"], schedules, goals)
    assert "x1lim:b:export:3000" not in coord._event_state and "x1lim:bb:export:3000" in coord._event_state, coord._event_state
    coord._event_state.pop("x1lim:bb:export:3000")
    await mgr.delete_device("b")
    await hass.async_block_till_done()
    print("removed  : the battery's X1 limit record goes, another battery's (a longer name) stays")

    # ---- what-if with no battery sizes: said plainly
    coord.apply_settings({**h.entry.options, "compare_tariffs": "Go; peak=0.30; cheap=0.10; window=00:30-05:30"})
    for i in range(3):
        d = (dt_util.now() - dtm.timedelta(days=i + 1)).strftime("%Y-%m-%d")
        coord.usage.days[d] = {"imp": [0.2] * 48, "exp": [0.0] * 48, "load": [0.3] * 48, "pv": [0.0] * 48}
    real_adapters, coord.adapters = coord.adapters, []
    try:
        coord.whatif(7, {"reserve": 10}, {"reserve": 20})
        raise AssertionError("a what-if without any battery size was worked out")
    except ValueError as err:
        assert "capacity and charge power are not known" in str(err), err
    coord.adapters = real_adapters
    print("what-if  : no battery sizes: said plainly")

    # ---- HomePower removed or reloading while the panel or a dialog is open
    got = {}

    class Connection:
        def send_result(self, i, result=None):
            got["result"] = result

        def send_error(self, i, code, message):
            got["error"] = message

    real_cfg = hass.config_entries
    hass.config_entries = SimpleNamespace(**vars(real_cfg))
    hass.config_entries.async_entries = lambda d=None: []
    await raw(H.ws_save_settings)(hass, Connection(), {"id": 1, "settings": {"price_peak": "30"}})
    hass.config_entries = real_cfg
    assert "try again" in got.get("error", ""), got

    real_opt, options_flow.running_manager = options_flow.running_manager, lambda hass_: None
    real_cf, config_flow.running_manager = config_flow.running_manager, lambda hass_: None
    try:
        f = options_flow.HomePowerOptionsFlow()
        f.hass, f.flow_id, f.handler, f._d = hass, "o", "e1", {"kind": "anker_e5000_pro"}
        try:
            await f.async_step_anker_find()
            raise AssertionError("a dialog went on with HomePower unloaded")
        except AbortFlow as err:
            assert err.reason == "not_loaded", err.reason
        cf = config_flow.HomePowerConfigFlow()
        cf.hass, cf.flow_id, cf.handler, cf.context = hass, "c", "homepower", {"source": "integration_discovery"}
        cf._raw, cf._info = {"kind": "anker_e5000_pro", "connection": {"host": "10.0.0.9"}}, \
            {"capacity_wh": 5000, "max_charge_w": 2500, "max_discharge_w": 2500}
        r = await cf.async_step_discovery_details({})
        assert r["type"] == "abort" and r["reason"] == "not_loaded", r
    finally:
        options_flow.running_manager, config_flow.running_manager = real_opt, real_cf
    print("unloaded : the panel says so; an open dialog and a found battery's set-up end without saving")

    await h.stop()
    print("E2E LESS COMMON OK")


asyncio.run(main())
