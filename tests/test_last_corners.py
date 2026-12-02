"""The last corners of the core and the EcoFlow live feed that no other test reaches."""
import asyncio
from datetime import datetime, timedelta, timezone

from hp.drivers.ecoflow_live import EcoFlowLive

from core.dayplan import plan_day
from core.insights import HealthTrend
from core.meters import _x1_volts
from core.rates import Slot


def test_day_plan_skips_a_slot_that_ends_before_it_starts():
    now = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    h = timedelta(hours=1)
    slots = [Slot(now + 2 * h, now + h, 0.30),                 # damaged: ends before it starts
             Slot(now + 2 * h, now + 3 * h, 0.40), Slot(now + 3 * h, now + 4 * h, 0.05)]
    plan = plan_day(now, slots, None, None, budget_wh=5000, export_max_w=0)
    assert plan is not None
    assert [s.start for s in plan.slots] == [now + 2 * h]       # only the real slot before the cheapest is planned


def test_x1_meter_voltage_not_read_is_none():
    assert _x1_volts(None) is None
    assert _x1_volts(240) == 240.0 and _x1_volts(2401) == 240.1


def test_health_trend_drops_a_damaged_day_key():
    days = {f"2026-03-{d:02d}": {"tmax": 30, "spread": 1.0} for d in range(1, 20)}
    trend = HealthTrend({"a": {**days, "junk": {"tmax": 30, "spread": 9.0}, "2026-3-20": {"tmax": 30, "spread": 9.0}}})
    assert set(trend.days["a"]) == set(days)                    # not taken as "today" (it sorts after the real days)
    assert trend.warning("a") is None


def test_live_feed_subscribe_with_nothing_to_subscribe_or_a_failing_broker():
    class Client:
        calls = 0

        async def subscribe(self, topics):
            Client.calls += 1
            raise OSError("broker gone")

    async def go():
        hub = EcoFlowLive(api=None, loop=asyncio.get_running_loop())
        await hub._subscribe(Client(), [])                       # no batteries: nothing asked
        await hub._subscribe(Client(), ["SN1"])                  # no account yet: nothing asked
        assert Client.calls == 0
        hub._account = "acct"
        await hub._subscribe(Client(), ["SN1"])                  # the broker refuses: logged, tried again at the next reconnect
        assert Client.calls == 1

    asyncio.run(go())


def test_every_day_record_drops_a_day_that_is_no_date():
    from core.energy import Ledger, is_day
    from core.insights import DailyStats, PlanLog, UsageHistory
    from core.pv_health import PvHealth
    from core.sockets import SocketLog
    from core.solar_forecast import SolarForecastLog
    from core.tracking import Availability, OwnCounters
    from core.weather import TempLog

    assert is_day("2026-03-01") and not any(is_day(x) for x in ("junk", "2026-3-01", "2026-02-30", 20260301, None, "2026-03-01x"))
    day, bad = "2026-03-01", "zzzz-99-99"
    z48, z8, pair = [0.0] * 48, [0.0] * 8, [1.0, 2.0]
    loaded = [
        Ledger({day: {"value": 1.0}, bad: {"value": 1.0}}).days,
        DailyStats({day: {"pv": 1.0}, bad: {"pv": 1.0}}).days,
        UsageHistory({day: {"imp": z48, "exp": z48}, bad: {"imp": z48, "exp": z48}}).days,
        PlanLog({day: {"a": {k: z48 for k in ("ps", "pn", "as", "an")}}, bad: {"a": {k: z48 for k in ("ps", "pn", "as", "an")}}}).days,
        HealthTrend({"a": {day: {"tmax": 1}, bad: {"tmax": 1}}}).days["a"],
        OwnCounters({"a": {day: {k: pair for k in ("own0", "hp0", "own", "hp")}, bad: {k: pair for k in ("own0", "hp0", "own", "hp")}}}).days["a"],
        Availability({"a": {day: {"ok_s": 1}, bad: {"ok_s": 1}}}).days["a"],
        PvHealth({"a": {"days": {day: z8, bad: z8}}}).days["a"],
        SocketLog({day: {"s": {"kwh": z48}}, bad: {"s": {"kwh": z48}}}).days,
        SolarForecastLog({day: {"first": 1.0}, bad: {"first": 1.0}}).days,
        TempLog({day: [1.0, 1.0], bad: [1.0, 1.0]}).days,
    ]
    for days in loaded:
        assert list(days) == [day], days
    # a real day whose rows are damaged: each damaged row dropped, the good one kept
    plan = PlanLog({day: {"a": {k: z48 for k in ("ps", "pn", "as", "an")}, "b": {"ps": z48}, "c": {k: 5 for k in ("ps", "pn", "as", "an")},
                          "d": {k: ["x"] * 48 for k in ("ps", "pn", "as", "an")}}})
    assert list(plan.days[day]) == ["a"]
