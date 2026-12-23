"""The look-ahead against the schedules themselves, asked minute by minute (#764): windows that do not start on a quarter
hour, across midnight, seasons, date overrides and both clock changes."""
import random
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from core.models import Desired, Mode
from core.preview import find_conflicts, preview
from core.schedule import ScheduleEntry, resolve_entry


def entry(i, start, end, mode=Mode.CHARGE, **kw):
    return ScheduleEntry(id=i, device_ids=frozenset(), start=start, end=end, desired=Desired(mode, 1000), **kw)


def test_a_window_off_the_quarter_hour_is_shown_as_it_is():
    now = datetime(2026, 12, 23, 1, 7)
    got = preview([entry("s", time(5, 20), time(5, 28))], ["a"], now)["a"]
    assert [(s.start, s.end) for s in got] == [(datetime(2026, 12, 23, 5, 20), datetime(2026, 12, 23, 5, 28))]
    clash = find_conflicts([entry("s", time(5, 20), time(5, 28)), entry("t", time(5, 25), time(6), Mode.HOLD)], ["a"], now, hours=24)
    assert [(c["start"].time(), c["end"].time()) for c in clash] == [(time(5, 25), time(5, 28))]


@pytest.mark.parametrize("zone,day", [("Europe/London", date(2026, 3, 28)), ("Europe/London", date(2026, 10, 24)),
                                      ("Australia/Lord_Howe", date(2026, 4, 4)), ("America/New_York", date(2026, 12, 31))])
def test_the_look_ahead_is_what_the_schedules_say_each_minute(zone, day):
    rnd, tz = random.Random(day.toordinal()), ZoneInfo(zone)
    for _ in range(6):
        entries = []
        for i in range(rnd.randrange(1, 5)):
            kw = rnd.choice([{}, {"days": frozenset(rnd.sample(range(7), 4))}, {"on_date": day + timedelta(days=rnd.randrange(2))},
                             {"season_start": (12, 1), "season_end": (3, 28)}, {"all_day": True}, {"enabled": False}])
            entries.append(entry(f"s{i}", time(rnd.randrange(24), rnd.randrange(60)), time(rnd.randrange(24), rnd.randrange(60)),
                                 rnd.choice([Mode.CHARGE, Mode.HOLD]), priority=rnd.randrange(3), **kw))
        now = datetime.combine(day, time(rnd.randrange(24), rnd.randrange(60)), tz)
        segs = preview(entries, ["a"], now, hours=36)["a"]
        spans = [(s.start.astimezone(timezone.utc), s.end.astimezone(timezone.utc), s.source) for s in segs]
        t0 = now.astimezone(timezone.utc)
        for m in range(36 * 60):
            t = t0 + timedelta(minutes=m)
            said = [x[2] for x in spans if x[0] <= t < x[1]]
            e = resolve_entry(entries, "a", t.astimezone(tz))
            assert said == ([f"schedule {e.id}"] if e else []), (zone, now, t, said, e)
